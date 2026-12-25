"""The reference interpreter: runs the syntax tree directly.

This engine is deliberately simple. It has no bytecode, no optimiser and no
garbage collector of its own (Python's does the work). Its only job is to be
easy to believe, so the bytecode VM can be checked against it.

Variables live in a chain of ``Env`` objects keyed by the ``Decl`` the
resolver attached to each name.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from . import semantics
from . import syntax as S
from .errors import (
    E_ARITY,
    E_FLOOR,
    E_GET_TARGET,
    E_INDEX_RANGE,
    E_INDEX_SET,
    E_INDEX_TARGET,
    E_INDEX_TYPE,
    E_LEN,
    E_NO_PROPERTY,
    E_NOT_CALLABLE,
    E_NUM_RANGE,
    E_POP,
    E_POP_EMPTY,
    E_PUSH,
    E_RANGE,
    E_SET_TARGET,
    E_SQRT,
    E_STACK,
    E_SUPERCLASS,
    E_UNDEF_GLOBAL,
    FRAMES_MAX,
    MAX_PRINT_DEPTH,
    EmberRuntimeError,
    StepLimitExceeded,
)
from .resolver import GlobalTable


class Env:
    """One scope's variables, with a link to the enclosing scope."""

    __slots__ = ("values", "parent")

    def __init__(self, values: dict, parent: Env | None) -> None:
        self.values = values
        self.parent = parent


class TwFunction:
    __slots__ = ("node", "closure")

    def __init__(self, node: S.Function, closure: Env | None) -> None:
        self.node = node
        self.closure = closure

    def bind(self, instance: TwInstance) -> TwFunction:
        """A copy of this method whose ``this`` is ``instance``."""
        return TwFunction(self.node, Env({self.node.this_decl: instance}, self.closure))


class TwClass:
    __slots__ = ("name", "superclass", "methods")

    def __init__(self, name: str, superclass: TwClass | None) -> None:
        self.name = name
        self.superclass = superclass
        self.methods: dict[str, TwFunction] = {}

    def find(self, name: str) -> TwFunction | None:
        klass: TwClass | None = self
        while klass is not None:
            method = klass.methods.get(name)
            if method is not None:
                return method
            klass = klass.superclass
        return None


class TwInstance:
    __slots__ = ("klass", "fields")

    def __init__(self, klass: TwClass) -> None:
        self.klass = klass
        self.fields: dict[str, object] = {}


class TwList:
    __slots__ = ("items",)

    def __init__(self, items: list) -> None:
        self.items = items


class TwNative:
    __slots__ = ("name", "arity", "fn")

    def __init__(self, name: str, arity: int, fn: Callable) -> None:
        self.name = name
        self.arity = arity
        self.fn = fn


class _Return(Exception):
    def __init__(self, value: object) -> None:
        self.value = value


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


def stringify(value: object, depth: int = 0, active: set[int] | None = None) -> str:
    """The text ``print`` writes for a value."""
    kind = type(value)
    if kind is str:
        return value
    if value is None:
        return "nil"
    if kind is bool:
        return "true" if value else "false"
    if kind is int or kind is float:
        return semantics.format_number(value)
    if kind is TwList:
        active = active if active is not None else set()
        if depth >= MAX_PRINT_DEPTH or id(value) in active:
            return "[...]"
        active.add(id(value))
        text = "[" + ", ".join(stringify(v, depth + 1, active) for v in value.items) + "]"
        active.discard(id(value))
        return text
    if kind is TwFunction:
        return f"<fn {value.node.name}>" if value.node.name else "<fn>"
    if kind is TwClass:
        return f"<class {value.name}>"
    if kind is TwInstance:
        return f"<{value.klass.name} instance>"
    return f"<native fn {value.name}>"


def type_name(value: object) -> str:
    kind = type(value)
    if value is None:
        return "nil"
    if kind is bool:
        return "bool"
    if kind is int:
        return "int"
    if kind is float:
        return "float"
    if kind is str:
        return "string"
    if kind is TwList:
        return "list"
    if kind is TwClass:
        return "class"
    if kind is TwInstance:
        return "instance"
    return "function"


def _native_len(args: list) -> object:
    value = args[0]
    if type(value) is str:
        return len(value)
    if type(value) is TwList:
        return len(value.items)
    raise EmberRuntimeError(E_LEN)


def _native_push(args: list) -> object:
    if type(args[0]) is not TwList:
        raise EmberRuntimeError(E_PUSH)
    args[0].items.append(args[1])
    return None


def _native_pop(args: list) -> object:
    if type(args[0]) is not TwList:
        raise EmberRuntimeError(E_POP)
    if not args[0].items:
        raise EmberRuntimeError(E_POP_EMPTY)
    return args[0].items.pop()


def _native_floor(args: list) -> object:
    value = args[0]
    if type(value) is int:
        return value
    if type(value) is not float or math.isnan(value) or math.isinf(value):
        raise EmberRuntimeError(E_FLOOR)
    return math.floor(value)


def _native_sqrt(args: list) -> object:
    value = args[0]
    if not semantics.is_number(value) or value < 0:
        raise EmberRuntimeError(E_SQRT)
    return math.sqrt(value)


_NATIVES = {
    "clock": (0, lambda args: time.perf_counter()),
    "len": (1, _native_len),
    "push": (2, _native_push),
    "pop": (1, _native_pop),
    "str": (1, lambda args: stringify(args[0])),
    "floor": (1, _native_floor),
    "sqrt": (1, _native_sqrt),
    "type": (1, lambda args: type_name(args[0])),
}


class Interpreter:
    """Runs resolved syntax trees. Keeps its globals between runs (for the REPL)."""

    def __init__(
        self, table: GlobalTable, write: Callable[[str], object], max_steps: int | None = None
    ) -> None:
        self.write = write
        self.max_steps = max_steps
        self.steps_left = 0
        self.depth = 0
        self.globals: dict[S.Decl, object] = {}
        for name, (arity, fn) in _NATIVES.items():
            self.globals[table.by_name[name]] = TwNative(name, arity, fn)
        self._exec = {
            S.ExprStmt: self.exec_expr,
            S.Print: self.exec_print,
            S.Let: self.exec_let,
            S.Block: self.exec_block,
            S.If: self.exec_if,
            S.While: self.exec_while,
            S.ForRange: self.exec_for,
            S.Break: self.exec_break,
            S.Continue: self.exec_continue,
            S.Return: self.exec_return,
            S.FnDecl: self.exec_fn,
            S.ClassDecl: self.exec_class,
        }
        self._eval = {
            S.Literal: self.eval_literal,
            S.ListLiteral: self.eval_list,
            S.Variable: self.eval_variable,
            S.Assign: self.eval_assign,
            S.Unary: self.eval_unary,
            S.Binary: self.eval_binary,
            S.Logical: self.eval_logical,
            S.Call: self.eval_call,
            S.Get: self.eval_get,
            S.Set: self.eval_set,
            S.Index: self.eval_index,
            S.IndexSet: self.eval_index_set,
            S.This: self.eval_variable,
            S.SuperCall: self.eval_super,
            S.Lambda: self.eval_lambda,
        }

    # --- entry point -----------------------------------------------------------

    def run(self, stmts: list[S.Node]) -> None:
        self.steps_left = self.max_steps if self.max_steps is not None else 1 << 62
        self.depth = 0
        try:
            for stmt in stmts:
                self._exec[type(stmt)](stmt, None)
        except RecursionError:
            raise EmberRuntimeError(E_STACK) from None

    def step(self) -> None:
        """Count one loop turn or one function call against the budget."""
        self.steps_left -= 1
        if self.steps_left < 0:
            raise StepLimitExceeded("step limit exceeded")

    # --- variables ---------------------------------------------------------------

    def lookup(self, decl: S.Decl, env: Env | None) -> object:
        if decl.is_global:
            try:
                return self.globals[decl]
            except KeyError:
                raise EmberRuntimeError(E_UNDEF_GLOBAL.format(name=decl.name)) from None
        while decl not in env.values:
            env = env.parent
        return env.values[decl]

    def define(self, decl: S.Decl, value: object, env: Env | None) -> None:
        if decl.is_global:
            self.globals[decl] = value
        else:
            env.values[decl] = value

    # --- statements --------------------------------------------------------------

    def exec_expr(self, node: S.ExprStmt, env: Env | None) -> None:
        self._eval[type(node.expr)](node.expr, env)

    def exec_print(self, node: S.Print, env: Env | None) -> None:
        value = self._eval[type(node.expr)](node.expr, env)
        try:
            text = stringify(value)
        except EmberRuntimeError as err:
            raise EmberRuntimeError(err.message, node.line, node.col) from None
        self.write(text + "\n")

    def exec_let(self, node: S.Let, env: Env | None) -> None:
        value = None if node.init is None else self._eval[type(node.init)](node.init, env)
        self.define(node.decl, value, env)

    def exec_block(self, node: S.Block, env: Env | None) -> None:
        inner = Env({}, env)
        for stmt in node.stmts:
            self._exec[type(stmt)](stmt, inner)

    def exec_if(self, node: S.If, env: Env | None) -> None:
        if semantics.truthy(self._eval[type(node.cond)](node.cond, env)):
            self.exec_block(node.then, env)
        elif node.otherwise is not None:
            self._exec[type(node.otherwise)](node.otherwise, env)

    def exec_while(self, node: S.While, env: Env | None) -> None:
        while semantics.truthy(self._eval[type(node.cond)](node.cond, env)):
            try:
                self.exec_block(node.body, env)
            except _Break:
                break
            except _Continue:
                pass
            self.step()

    def exec_for(self, node: S.ForRange, env: Env | None) -> None:
        counter = self._eval[type(node.start)](node.start, env)
        end = self._eval[type(node.end)](node.end, env)
        if type(counter) is not int or type(end) is not int:
            raise EmberRuntimeError(E_RANGE, node.line, node.col)
        while counter < end:
            # A fresh variable every turn, so closures made in the body each keep their own.
            try:
                self.exec_block(node.body, Env({node.decl: counter}, env))
            except _Break:
                break
            except _Continue:
                pass
            counter += 1
            self.step()

    def exec_break(self, node: S.Break, env: Env | None) -> None:
        raise _Break

    def exec_continue(self, node: S.Continue, env: Env | None) -> None:
        raise _Continue

    def exec_return(self, node: S.Return, env: Env | None) -> None:
        raise _Return(None if node.value is None else self._eval[type(node.value)](node.value, env))

    def exec_fn(self, node: S.FnDecl, env: Env | None) -> None:
        self.define(node.decl, TwFunction(node.function, env), env)

    def exec_class(self, node: S.ClassDecl, env: Env | None) -> None:
        superclass = None
        method_env = env
        if node.superclass is not None:
            superclass = self.eval_variable(node.superclass, env)
            if type(superclass) is not TwClass:
                raise EmberRuntimeError(E_SUPERCLASS, node.superclass.line, node.superclass.col)
            method_env = Env({node.super_decl: superclass}, env)
        klass = TwClass(node.name, superclass)
        self.define(node.decl, klass, env)
        for method in node.methods:
            klass.methods[method.name] = TwFunction(method, method_env)

    # --- expressions -------------------------------------------------------------

    def eval_literal(self, node: S.Literal, env: Env | None) -> object:
        return node.value

    def eval_list(self, node: S.ListLiteral, env: Env | None) -> object:
        return TwList([self._eval[type(item)](item, env) for item in node.items])

    def eval_variable(self, node: S.Variable | S.This, env: Env | None) -> object:
        try:
            return self.lookup(node.decl, env)
        except EmberRuntimeError as err:
            raise EmberRuntimeError(err.message, node.line, node.col) from None

    def eval_assign(self, node: S.Assign, env: Env | None) -> object:
        value = self._eval[type(node.value)](node.value, env)
        decl = node.decl
        if decl.is_global:
            if decl not in self.globals:
                message = E_UNDEF_GLOBAL.format(name=decl.name)
                raise EmberRuntimeError(message, node.line, node.col)
            self.globals[decl] = value
        else:
            while decl not in env.values:
                env = env.parent
            env.values[decl] = value
        return value

    def eval_unary(self, node: S.Unary, env: Env | None) -> object:
        value = self._eval[type(node.operand)](node.operand, env)
        if node.op == "!":
            return not semantics.truthy(value)
        try:
            return semantics.negate(value)
        except EmberRuntimeError as err:
            raise EmberRuntimeError(err.message, node.line, node.col) from None

    def eval_binary(self, node: S.Binary, env: Env | None) -> object:
        left = self._eval[type(node.left)](node.left, env)
        right = self._eval[type(node.right)](node.right, env)
        try:
            return semantics.binary(node.op, left, right)
        except EmberRuntimeError as err:
            raise EmberRuntimeError(err.message, node.line, node.col) from None

    def eval_logical(self, node: S.Logical, env: Env | None) -> object:
        left = self._eval[type(node.left)](node.left, env)
        if semantics.truthy(left) == (node.op == "or"):
            return left
        return self._eval[type(node.right)](node.right, env)

    def eval_lambda(self, node: S.Lambda, env: Env | None) -> object:
        return TwFunction(node.function, env)

    def eval_get(self, node: S.Get, env: Env | None) -> object:
        return self.get_property(self._eval[type(node.obj)](node.obj, env), node)

    def get_property(self, obj: object, node: S.Get) -> object:
        if type(obj) is not TwInstance:
            raise EmberRuntimeError(E_GET_TARGET, node.line, node.col)
        if node.name in obj.fields:
            return obj.fields[node.name]
        method = obj.klass.find(node.name)
        if method is None:
            raise EmberRuntimeError(E_NO_PROPERTY.format(name=node.name), node.line, node.col)
        return method.bind(obj)

    def eval_set(self, node: S.Set, env: Env | None) -> object:
        obj = self._eval[type(node.obj)](node.obj, env)
        value = self._eval[type(node.value)](node.value, env)
        if type(obj) is not TwInstance:
            raise EmberRuntimeError(E_SET_TARGET, node.line, node.col)
        obj.fields[node.name] = value
        return value

    def check_index(self, obj: object, index: object, node: S.Node, for_write: bool) -> list | str:
        if type(obj) is TwList:
            sequence = obj.items
        elif type(obj) is str and not for_write:
            sequence = obj
        else:
            message = E_INDEX_SET if for_write else E_INDEX_TARGET
            raise EmberRuntimeError(message, node.line, node.col)
        if type(index) is not int:
            raise EmberRuntimeError(E_INDEX_TYPE, node.line, node.col)
        if index < 0 or index >= len(sequence):
            message = E_INDEX_RANGE.format(index=index, length=len(sequence))
            raise EmberRuntimeError(message, node.line, node.col)
        return sequence

    def eval_index(self, node: S.Index, env: Env | None) -> object:
        obj = self._eval[type(node.obj)](node.obj, env)
        index = self._eval[type(node.index)](node.index, env)
        return self.check_index(obj, index, node, False)[index]

    def eval_index_set(self, node: S.IndexSet, env: Env | None) -> object:
        obj = self._eval[type(node.obj)](node.obj, env)
        index = self._eval[type(node.index)](node.index, env)
        value = self._eval[type(node.value)](node.value, env)
        self.check_index(obj, index, node, True)[index] = value
        return value

    # --- calls ---------------------------------------------------------------------

    def eval_call(self, node: S.Call, env: Env | None) -> object:
        target = node.callee
        if type(target) is S.Get:
            # A method call: receiver first, then the arguments, and only then is
            # the method looked up. The VM's INVOKE instruction works the same way.
            receiver = self._eval[type(target.obj)](target.obj, env)
            args = [self._eval[type(arg)](arg, env) for arg in node.args]
            callee = self.get_property(receiver, target)
        else:
            callee = self._eval[type(target)](target, env)
            args = [self._eval[type(arg)](arg, env) for arg in node.args]
        return self.call_value(callee, args, node.line, node.col)

    def eval_super(self, node: S.SuperCall, env: Env | None) -> object:
        args = [self._eval[type(arg)](arg, env) for arg in node.args]
        instance = self.lookup(node.this_decl, env)
        superclass = self.lookup(node.super_decl, env)
        method = superclass.find(node.method)
        if method is None:
            raise EmberRuntimeError(E_NO_PROPERTY.format(name=node.method), node.line, node.col)
        return self.call_function(method.bind(instance), args, node.call_line, node.call_col)

    def call_value(self, callee: object, args: list, line: int, col: int) -> object:
        kind = type(callee)
        if kind is TwFunction:
            return self.call_function(callee, args, line, col)
        if kind is TwClass:
            instance = TwInstance(callee)
            init = callee.find("init")
            if init is not None:
                self.call_function(init.bind(instance), args, line, col)
            elif args:
                raise EmberRuntimeError(E_ARITY.format(want=0, got=len(args)), line, col)
            return instance
        if kind is TwNative:
            if len(args) != callee.arity:
                message = E_ARITY.format(want=callee.arity, got=len(args))
                raise EmberRuntimeError(message, line, col)
            try:
                return callee.fn(args)
            except EmberRuntimeError as err:
                raise EmberRuntimeError(err.message, line, col) from None
            except OverflowError:
                raise EmberRuntimeError(E_NUM_RANGE, line, col) from None
        raise EmberRuntimeError(E_NOT_CALLABLE, line, col)

    def call_function(self, function: TwFunction, args: list, line: int, col: int) -> object:
        node = function.node
        if len(args) != len(node.params):
            message = E_ARITY.format(want=len(node.params), got=len(args))
            raise EmberRuntimeError(message, line, col)
        if self.depth >= FRAMES_MAX:
            raise EmberRuntimeError(E_STACK, line, col)
        self.step()
        env = Env(dict(zip(node.param_decls, args, strict=True)), function.closure)
        self.depth += 1
        result = None
        try:
            for stmt in node.body:
                self._exec[type(stmt)](stmt, env)
        except _Return as signal:
            result = signal.value
        finally:
            self.depth -= 1
        if node.kind == "init":
            return function.closure.values[node.this_decl]
        return result
