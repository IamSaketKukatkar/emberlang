"""Compiler: resolved syntax tree to bytecode.

Each function in the program becomes one ``FunctionProto``: a flat list of
integers (the code), a constant table, and a table saying which source
position every code word came from (for error messages).

Local variables are not stored by name. A local lives in a stack slot, and the
compiler knows which slot because it keeps count of what is on the stack at
every point. The compiler first builds a list of ``Instr`` objects whose jumps
point at instruction numbers; the optimiser works on that list; ``assemble``
then flattens it and turns the jump targets into code offsets.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import faults, optimizer
from . import opcodes as op
from . import syntax as S
from .bytecode import FunctionProto, Instr, assemble
from .fold import fold_program


@dataclass(frozen=True)
class CompileOptions:
    """Which optimisations to apply. Each can be switched off on its own."""

    fold: bool = True
    peephole: bool = True
    superinstructions: bool = True


class _Loop:
    __slots__ = ("kind", "start", "locals_at_entry", "breaks", "continues")

    def __init__(self, kind: str, start: int, locals_at_entry: int) -> None:
        self.kind = kind
        self.start = start
        self.locals_at_entry = locals_at_entry
        self.breaks: list[int] = []
        self.continues: list[int] = []


class _FunctionState:
    """Everything the compiler tracks while it is inside one function."""

    def __init__(self, enclosing: _FunctionState | None, proto: FunctionProto) -> None:
        self.enclosing = enclosing
        self.proto = proto
        self.instrs: list[Instr] = []
        self.constant_index: dict[tuple, int] = {}
        self.locals: dict[S.Decl, int] = {}
        self.scopes: list[list[S.Decl | None]] = [[]]
        self.local_count = 1  # slot 0 holds the function itself (or 'this')
        self.upvalue_index: dict[S.Decl, int] = {}
        self.loops: list[_Loop] = []


_BINARY_OPS = {
    "+": op.ADD,
    "-": op.SUB,
    "*": op.MUL,
    "/": op.DIV,
    "%": op.MOD,
    "==": op.EQ,
    "!=": op.NE,
    "<": op.LT,
    "<=": op.LE,
    ">": op.GT,
    ">=": op.GE,
}


class Compiler:
    def __init__(self, options: CompileOptions) -> None:
        self.options = options
        self.state: _FunctionState = None  # type: ignore[assignment]

    # --- entry point -----------------------------------------------------------

    def compile_script(self, stmts: list[S.Node]) -> FunctionProto:
        self.state = _FunctionState(None, FunctionProto("<script>", 0, "script"))
        for stmt in stmts:
            self.stmt(stmt)
        end = (stmts[-1].line, stmts[-1].col) if stmts else (1, 1)
        self.emit(op.NIL, end)
        self.emit(op.RETURN, end)
        return self.finish()

    def finish(self) -> FunctionProto:
        state = self.state
        instrs = state.instrs
        if self.options.peephole:
            instrs = optimizer.peephole(instrs)
        if self.options.superinstructions:
            instrs = optimizer.fuse(instrs)
        assemble(instrs, state.proto)
        self.state = state.enclosing  # type: ignore[assignment]
        return state.proto

    # --- emitting ----------------------------------------------------------------

    def emit(self, opcode: int, pos: tuple[int, int], *args: int) -> int:
        self.state.instrs.append(Instr(opcode, list(args), pos))
        return len(self.state.instrs) - 1

    def emit_jump(self, opcode: int, pos: tuple[int, int]) -> int:
        return self.emit(opcode, pos, -1)

    def patch(self, jump: int) -> None:
        """Point a forward jump at the next instruction to be emitted."""
        self.state.instrs[jump].args[0] = len(self.state.instrs)

    def constant(self, value: object) -> int:
        state = self.state
        # repr() keeps 0.0 and -0.0 apart, and the type keeps 1, 1.0 and true apart.
        key = (type(value), repr(value)) if not isinstance(value, FunctionProto) else (id(value),)
        index = state.constant_index.get(key)
        if index is None:
            index = len(state.proto.constants)
            state.proto.constants.append(value)
            state.constant_index[key] = index
        return index

    # --- scopes and variables ------------------------------------------------------

    def add_local(self, decl: S.Decl | None) -> int:
        """Record that the value now on top of the stack is a local variable."""
        state = self.state
        slot = state.local_count
        state.scopes[-1].append(decl)
        if decl is not None:
            state.locals[decl] = slot
        state.local_count += 1
        return slot

    def drop(self, decl: S.Decl | None, pos: tuple[int, int]) -> None:
        """Remove one local from the stack; a captured one must be saved first."""
        self.emit(op.CLOSE_UPVALUE if decl is not None and decl.captured else op.POP, pos)

    def begin_scope(self) -> None:
        self.state.scopes.append([])

    def end_scope(self, pos: tuple[int, int]) -> None:
        state = self.state
        for decl in reversed(state.scopes.pop()):
            self.drop(decl, pos)
            if decl is not None:
                del state.locals[decl]
            state.local_count -= 1

    def drop_down_to(self, local_count: int, pos: tuple[int, int]) -> None:
        """Emit the pops for leaving a loop body early (break / continue).

        Only emits code: the compiler's own bookkeeping is untouched, because
        the code after the jump is still inside those scopes.
        """
        count = self.state.local_count
        for scope in reversed(self.state.scopes):
            for decl in reversed(scope):
                if count <= local_count:
                    return
                self.drop(decl, pos)
                count -= 1

    def upvalue(self, state: _FunctionState, decl: S.Decl) -> int:
        """Index of ``decl`` among the variables ``state``'s function captures."""
        index = state.upvalue_index.get(decl)
        if index is not None:
            return index
        outer = state.enclosing
        if decl in outer.locals:
            entry = (True, outer.locals[decl])
        else:
            entry = (False, self.upvalue(outer, decl))
        state.proto.upvalues.append(entry)
        index = len(state.proto.upvalues) - 1
        state.upvalue_index[decl] = index
        return index

    def load(self, decl: S.Decl, pos: tuple[int, int]) -> None:
        state = self.state
        if decl.is_global:
            self.emit(op.GET_GLOBAL, pos, decl.index)
        elif decl in state.locals:
            self.emit(op.GET_LOCAL, pos, state.locals[decl])
        else:
            self.emit(op.GET_UPVALUE, pos, self.upvalue(state, decl))

    def define(self, decl: S.Decl, pos: tuple[int, int]) -> None:
        """Bind the value on top of the stack to a newly declared variable."""
        if decl.is_global:
            self.emit(op.DEFINE_GLOBAL, pos, decl.index)
        else:
            self.add_local(decl)

    # --- statements --------------------------------------------------------------

    def stmt(self, node: S.Node) -> None:
        kind = type(node)
        pos = (node.line, node.col)
        if kind is S.ExprStmt:
            self.expr(node.expr)
            self.emit(op.POP, pos)
        elif kind is S.Print:
            self.expr(node.expr)
            self.emit(op.PRINT, pos)
        elif kind is S.Let:
            if node.init is None:
                self.emit(op.NIL, pos)
            else:
                self.expr(node.init)
            self.define(node.decl, pos)
        elif kind is S.Block:
            self.begin_scope()
            for inner in node.stmts:
                self.stmt(inner)
            self.end_scope(pos)
        elif kind is S.If:
            self.expr(node.cond)
            skip_then = self.emit_jump(op.POP_JUMP_IF_FALSE, pos)
            self.stmt(node.then)
            if node.otherwise is None:
                self.patch(skip_then)
            else:
                skip_else = self.emit_jump(op.JUMP, pos)
                self.patch(skip_then)
                self.stmt(node.otherwise)
                self.patch(skip_else)
        elif kind is S.While:
            self.while_loop(node, pos)
        elif kind is S.ForRange:
            self.for_loop(node, pos)
        elif kind is S.Break or kind is S.Continue:
            self.leave_loop(kind is S.Break, pos)
        elif kind is S.Return:
            if self.state.proto.kind == "init":
                self.emit(op.GET_LOCAL, pos, 0)
            elif node.value is None:
                self.emit(op.NIL, pos)
            else:
                self.expr(node.value)
            self.emit(op.RETURN, pos)
        elif kind is S.FnDecl:
            if node.decl.is_global:
                self.closure(node.function, pos)
                self.emit(op.DEFINE_GLOBAL, pos, node.decl.index)
            else:
                # The slot is claimed first so the body can refer to itself.
                self.add_local(node.decl)
                self.closure(node.function, pos)
        elif kind is S.ClassDecl:
            self.class_decl(node, pos)
        else:  # pragma: no cover
            raise AssertionError(f"unknown statement {kind.__name__}")

    def while_loop(self, node: S.While, pos: tuple[int, int]) -> None:
        state = self.state
        loop = _Loop("while", len(state.instrs), state.local_count)
        self.expr(node.cond)
        exit_jump = self.emit_jump(op.POP_JUMP_IF_FALSE, pos)
        state.loops.append(loop)
        self.stmt(node.body)
        state.loops.pop()
        self.emit(op.LOOP, pos, loop.start)
        self.patch(exit_jump)
        for jump in loop.breaks:
            self.patch(jump)

    def for_loop(self, node: S.ForRange, pos: tuple[int, int]) -> None:
        """``for i in a..b``: two hidden locals (counter, limit) plus a fresh ``i`` per turn."""
        state = self.state
        self.expr(node.start)
        self.expr(node.end)
        self.begin_scope()
        counter = self.add_local(None)
        limit = self.add_local(None)
        self.emit(op.RANGE_CHECK, pos)
        loop = _Loop("for", len(state.instrs), state.local_count)
        self.emit(op.GET_LOCAL, pos, counter)
        self.emit(op.GET_LOCAL, pos, limit)
        self.emit(op.LT, pos)
        exit_jump = self.emit_jump(op.POP_JUMP_IF_FALSE, pos)

        self.begin_scope()
        self.emit(op.GET_LOCAL, pos, counter)
        self.add_local(node.decl)
        state.loops.append(loop)
        self.stmt(node.body)
        state.loops.pop()
        if faults.enabled("loop-no-close"):
            node.decl.captured = False
        self.end_scope(pos)

        for jump in loop.continues:
            self.patch(jump)
        self.emit(op.GET_LOCAL, pos, counter)
        self.emit(op.CONST, pos, self.constant(1))
        self.emit(op.ADD, pos)
        self.emit(op.SET_LOCAL, pos, counter)
        self.emit(op.POP, pos)
        self.emit(op.LOOP, pos, loop.start)
        self.patch(exit_jump)
        for jump in loop.breaks:
            self.patch(jump)
        self.end_scope(pos)

    def leave_loop(self, is_break: bool, pos: tuple[int, int]) -> None:
        loop = self.state.loops[-1]
        if not (is_break and faults.enabled("break-no-pop")):
            self.drop_down_to(loop.locals_at_entry, pos)
        if is_break:
            loop.breaks.append(self.emit_jump(op.JUMP, pos))
        elif loop.kind == "while":
            self.emit(op.LOOP, pos, loop.start)
        else:
            loop.continues.append(self.emit_jump(op.JUMP, pos))

    def closure(self, fn: S.Function, pos: tuple[int, int]) -> None:
        proto = self.function(fn)
        self.emit(op.CLOSURE, pos, self.constant(proto))

    def function(self, fn: S.Function) -> FunctionProto:
        proto = FunctionProto(fn.name, len(fn.params), fn.kind)
        self.state = _FunctionState(self.state, proto)
        if fn.this_decl is not None:
            self.state.locals[fn.this_decl] = 0
        for decl in fn.param_decls:
            self.add_local(decl)
        for stmt in fn.body:
            self.stmt(stmt)
        end = (fn.line, fn.col)
        if fn.kind == "init":
            self.emit(op.GET_LOCAL, end, 0)
        else:
            self.emit(op.NIL, end)
        self.emit(op.RETURN, end)
        return self.finish()

    def class_decl(self, node: S.ClassDecl, pos: tuple[int, int]) -> None:
        self.emit(op.CLASS, pos, self.constant(node.name))
        self.define(node.decl, pos)
        if node.superclass is not None:
            parent = node.superclass
            parent_pos = (parent.line, parent.col)
            self.load(parent.decl, parent_pos)
            self.begin_scope()
            self.add_local(node.super_decl)
            self.load(node.decl, pos)
            self.emit(op.INHERIT, parent_pos)
        self.load(node.decl, pos)
        for method in node.methods:
            method_pos = (method.line, method.col)
            self.closure(method, method_pos)
            self.emit(op.METHOD, method_pos, self.constant(method.name))
        self.emit(op.POP, pos)
        if node.superclass is not None:
            self.end_scope(pos)

    # --- expressions -------------------------------------------------------------

    def expr(self, node: S.Node) -> None:
        kind = type(node)
        pos = (node.line, node.col)
        if kind is S.Literal:
            value = node.value
            if value is None:
                self.emit(op.NIL, pos)
            elif value is True:
                self.emit(op.TRUE, pos)
            elif value is False:
                self.emit(op.FALSE, pos)
            else:
                self.emit(op.CONST, pos, self.constant(value))
        elif kind is S.Variable or kind is S.This:
            self.load(node.decl, pos)
        elif kind is S.Assign:
            self.expr(node.value)
            decl = node.decl
            if decl.is_global:
                self.emit(op.SET_GLOBAL, pos, decl.index)
            elif decl in self.state.locals:
                self.emit(op.SET_LOCAL, pos, self.state.locals[decl])
            else:
                self.emit(op.SET_UPVALUE, pos, self.upvalue(self.state, decl))
        elif kind is S.Binary:
            self.expr(node.left)
            self.expr(node.right)
            self.emit(_BINARY_OPS[node.op], pos)
        elif kind is S.Unary:
            self.expr(node.operand)
            self.emit(op.NOT if node.op == "!" else op.NEG, pos)
        elif kind is S.Logical:
            self.expr(node.left)
            is_and = node.op == "and"
            jump = self.emit_jump(
                op.JUMP_IF_FALSE_OR_POP if is_and else op.JUMP_IF_TRUE_OR_POP, pos
            )
            self.expr(node.right)
            self.patch(jump)
        elif kind is S.Call:
            self.call(node, pos)
        elif kind is S.Get:
            self.expr(node.obj)
            self.emit(op.GET_FIELD, pos, self.constant(node.name))
        elif kind is S.Set:
            self.expr(node.obj)
            self.expr(node.value)
            self.emit(op.SET_FIELD, pos, self.constant(node.name))
        elif kind is S.Index:
            self.expr(node.obj)
            self.expr(node.index)
            self.emit(op.GET_INDEX, pos)
        elif kind is S.IndexSet:
            self.expr(node.obj)
            self.expr(node.index)
            self.expr(node.value)
            self.emit(op.SET_INDEX, pos)
        elif kind is S.ListLiteral:
            for item in node.items:
                self.expr(item)
            self.emit(op.BUILD_LIST, pos, len(node.items))
        elif kind is S.Lambda:
            self.closure(node.function, pos)
        elif kind is S.SuperCall:
            self.load(node.this_decl, pos)
            for arg in node.args:
                self.expr(arg)
            self.load(node.super_decl, pos)
            index = self.emit(op.SUPER_INVOKE, (node.call_line, node.call_col))
            instr = self.state.instrs[index]
            instr.args = [self.constant(node.method), len(node.args)]
            instr.pos2 = pos
        else:  # pragma: no cover
            raise AssertionError(f"unknown expression {kind.__name__}")

    def call(self, node: S.Call, pos: tuple[int, int]) -> None:
        target = node.callee
        if type(target) is S.Get:
            # Method call: receiver, arguments, then look the method up and call it.
            self.expr(target.obj)
            for arg in node.args:
                self.expr(arg)
            name = self.constant(target.name)
            self.emit(op.BIND_CALLEE, (target.line, target.col), name, len(node.args))
        else:
            self.expr(target)
            for arg in node.args:
                self.expr(arg)
        self.emit(op.CALL, pos, len(node.args))


def compile_program(stmts: list[S.Node], options: CompileOptions) -> FunctionProto:
    """Compile a resolved program. ``stmts`` may be modified (constant folding)."""
    if options.fold:
        fold_program(stmts)
    return Compiler(options).compile_script(stmts)
