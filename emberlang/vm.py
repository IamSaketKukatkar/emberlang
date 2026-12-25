"""The bytecode virtual machine.

A stack machine: instructions push values onto one shared stack and pop their
operands off it. A function's local variables are simply the stack slots above
the place the function was called from (``base``), so reading a local is one
list index.

The main loop below is long on purpose. Calling a Python function costs more
than most of these instructions do, so each instruction's work is written out
inline, and the tests for the most common instructions come first.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from . import faults
from .bytecode import FunctionProto
from .errors import (
    E_ADD,
    E_ARITY,
    E_COMPARE,
    E_DIV_ZERO,
    E_FLOOR,
    E_GET_TARGET,
    E_INDEX_RANGE,
    E_INDEX_SET,
    E_INDEX_TARGET,
    E_INDEX_TYPE,
    E_INT_PRINT,
    E_LEN,
    E_NEGATE,
    E_NO_PROPERTY,
    E_NOT_CALLABLE,
    E_NUM_RANGE,
    E_NUMBERS,
    E_POP,
    E_POP_EMPTY,
    E_PUSH,
    E_RANGE,
    E_SET_TARGET,
    E_SQRT,
    E_STACK,
    E_STR_LONG,
    E_SUPERCLASS,
    E_UNDEF_GLOBAL,
    FRAMES_MAX,
    MAX_PRINT_DEPTH,
    MAX_STRING,
    EmberRuntimeError,
    InternalError,
    StepLimitExceeded,
)
from .heap import Heap
from .objects import (
    NativeFn,
    ObjBoundMethod,
    ObjClass,
    ObjClosure,
    ObjInstance,
    ObjList,
    ObjUpvalue,
)
from .opcodes import (
    ADD,
    ADD_CONST,
    BIND_CALLEE,
    BUILD_LIST,
    CALL,
    CLASS,
    CLOSE_UPVALUE,
    CLOSURE,
    CONST,
    DEC_LOCAL,
    DEFINE_GLOBAL,
    EQ,
    FALSE,
    GE,
    GET_LOCAL,
    GET_LOCAL_CONST,
    GET_LOCAL_FIELD,
    GET_UPVALUE,
    GT,
    INHERIT,
    INVOKE,
    JUMP,
    JUMP_IF_FALSE_OR_POP,
    JUMP_IF_NOT_EQ,
    JUMP_IF_NOT_GE,
    JUMP_IF_NOT_GT,
    JUMP_IF_NOT_LE,
    JUMP_IF_NOT_LT,
    JUMP_IF_NOT_LT_LOCALS,
    JUMP_IF_TRUE_OR_POP,
    LE,
    METHOD,
    MOD,
    NE,
    NEG,
    NIL,
    POP_JUMP_IF_TRUE,
    PRINT,
    RANGE_CHECK,
    RETURN,
    SET_FIELD_POP,
    SET_GLOBAL,
    SET_INDEX,
    SET_LOCAL_POP,
    SET_UPVALUE,
    SUB,
    TRUE,
)
from .resolver import GlobalTable


class _Undefined:
    """Marks a global slot whose ``let`` has not run yet."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<undefined>"


UNDEFINED = _Undefined()

_COMPARE_SYMBOLS = {LE: "<=", GT: ">", GE: ">="}
_JUMP_SYMBOLS = {JUMP_IF_NOT_LE: "<=", JUMP_IF_NOT_GT: ">", JUMP_IF_NOT_GE: ">="}


def stringify(value: object, depth: int = 0, active: set[int] | None = None) -> str:
    """The text ``print`` writes for a value."""
    kind = type(value)
    if kind is str:
        return value
    if value is None:
        return "nil"
    if kind is bool:
        return "true" if value else "false"
    if kind is float:
        return repr(value)
    if kind is int:
        try:
            return str(value)
        except ValueError:
            raise EmberRuntimeError(E_INT_PRINT) from None
    if kind is ObjList:
        active = active if active is not None else set()
        if depth >= MAX_PRINT_DEPTH or id(value) in active:
            return "[...]"
        active.add(id(value))
        text = "[" + ", ".join([stringify(v, depth + 1, active) for v in value.items]) + "]"
        active.discard(id(value))
        return text
    if kind is ObjBoundMethod:
        value = value.method
        kind = ObjClosure
    if kind is ObjClosure:
        name = value.function.name
        return f"<fn {name}>" if name else "<fn>"
    if kind is ObjClass:
        return f"<class {value.name}>"
    if kind is ObjInstance:
        return f"<{value.klass.name} instance>"
    if kind is NativeFn:
        return f"<native fn {value.name}>"
    raise InternalError(f"cannot print a value of Python type {kind.__name__}")


_TYPE_NAMES = {
    type(None): "nil",
    bool: "bool",
    int: "int",
    float: "float",
    str: "string",
    ObjList: "list",
    ObjClass: "class",
    ObjInstance: "instance",
    ObjClosure: "function",
    ObjBoundMethod: "function",
    NativeFn: "function",
}


def _native_len(args: list) -> object:
    value = args[0]
    if type(value) is str:
        return len(value)
    if type(value) is ObjList:
        return len(value.items)
    raise EmberRuntimeError(E_LEN)


def _native_push(args: list) -> object:
    if type(args[0]) is not ObjList:
        raise EmberRuntimeError(E_PUSH)
    args[0].items.append(args[1])
    return None


def _native_pop(args: list) -> object:
    if type(args[0]) is not ObjList:
        raise EmberRuntimeError(E_POP)
    if not args[0].items:
        raise EmberRuntimeError(E_POP_EMPTY)
    return args[0].items.pop()


def _native_floor(args: list) -> object:
    value = args[0]
    if type(value) is int:
        return value
    if type(value) is not float or value != value or value in (math.inf, -math.inf):
        raise EmberRuntimeError(E_FLOOR)
    return math.floor(value)


def _native_sqrt(args: list) -> object:
    value = args[0]
    if (type(value) is not int and type(value) is not float) or value < 0:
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
    "type": (1, lambda args: _TYPE_NAMES[type(args[0])]),
}


class VM:
    """Runs compiled functions. One VM keeps its globals and heap between runs."""

    def __init__(
        self,
        table: GlobalTable,
        write: Callable[[str], object],
        gc_stress: bool = False,
        max_steps: int | None = None,
    ) -> None:
        self.table = table
        self.write = write
        self.max_steps = max_steps
        self.stack: list = []
        #: Saved state of every caller: (closure, instruction pointer, stack base).
        self.frames: list[tuple[ObjClosure, int, int]] = []
        self.closure: ObjClosure | None = None
        self.open_upvalues: dict[int, ObjUpvalue] = {}
        self.globals: list = []
        self.heap = Heap(self._roots, stress=gc_stress)
        self.sync_globals()
        for name, (arity, fn) in _NATIVES.items():
            self.globals[table.by_name[name].index] = NativeFn(name, arity, fn)

    def sync_globals(self) -> None:
        """Make room for globals the compiler has declared since the last run."""
        missing = len(self.table.names) - len(self.globals)
        if missing > 0:
            self.globals.extend([UNDEFINED] * missing)

    # --- garbage collector hooks ---------------------------------------------------

    def _roots(self) -> list:
        """Everything the running program can reach without going through the heap."""
        roots = list(self.stack)
        roots.extend(frame[0] for frame in self.frames)
        roots.append(self.closure)
        roots.extend(self.open_upvalues.values())
        if not faults.enabled("gc-skip-globals"):
            roots.extend(self.globals)
        return roots

    def _capture(self, slot: int) -> ObjUpvalue:
        """The upvalue for a stack slot; closures that share a variable share it."""
        upvalue = self.open_upvalues.get(slot)
        if upvalue is None:
            upvalue = ObjUpvalue(slot)
            self.heap.track(upvalue)
            self.open_upvalues[slot] = upvalue
        return upvalue

    def _bind(self, instance: ObjInstance, name: str) -> ObjBoundMethod:
        """``instance.name`` where name is a method: package the two together.

        The caller keeps ``instance`` on the stack, so the allocation is safe.
        """
        method = instance.klass.methods.get(name)
        if method is None:
            raise EmberRuntimeError(E_NO_PROPERTY.format(name=name))
        bound = ObjBoundMethod(instance, method)
        self.heap.track(bound)
        return bound

    def _close_upvalues(self, from_slot: int) -> None:
        """Move every captured variable at or above ``from_slot`` off the stack."""
        open_upvalues = self.open_upvalues
        for slot in [s for s in open_upvalues if s >= from_slot]:
            upvalue = open_upvalues.pop(slot)
            upvalue.value = self.stack[slot]
            upvalue.slot = -1

    def reset(self) -> None:
        """Unwind after an error so the VM can be used again (the REPL does)."""
        try:
            self._close_upvalues(0)
        except Exception:  # noqa: BLE001 - best effort; the stack may be damaged
            self.open_upvalues.clear()
        self.stack.clear()
        self.frames.clear()
        self.closure = None

    @staticmethod
    def _where(closure: ObjClosure, ip: int) -> tuple[int, int]:
        """Source position of the instruction that was running at ``ip``."""
        try:
            return closure.function.positions[ip - 1]
        except Exception:  # noqa: BLE001 - only possible after heap corruption
            return (0, 0)

    def _trace(self, closure: ObjClosure, ip: int) -> list[tuple[str, int]]:
        """The chain of calls that led here, innermost first."""
        trace: list[tuple[str, int]] = []
        for frame_closure, frame_ip, _ in reversed([*self.frames, (closure, ip, 0)]):
            function = frame_closure.function
            if function is None:  # only possible after heap corruption
                break
            trace.append((function.name or "<fn>", function.positions[frame_ip - 1][0]))
        return trace

    def _failure(self, message: str, closure: ObjClosure, ip: int) -> EmberRuntimeError:
        """Build the error to raise for a failed instruction, and unwind the VM."""
        failure = EmberRuntimeError(message, *self._where(closure, ip))
        failure.trace = self._trace(closure, ip)
        self.reset()
        return failure

    # --- the interpreter loop --------------------------------------------------------

    def run(self, proto: FunctionProto) -> None:
        """Run a compiled script to the end. Raises EmberRuntimeError on failure."""
        self.sync_globals()
        heap = self.heap
        track = heap.track
        stack = self.stack
        frames = self.frames
        globals_ = self.globals
        open_upvalues = self.open_upvalues
        push = stack.append
        pop = stack.pop
        fault_list = faults.enabled("gc-list-early-pop")
        budget = self.max_steps if self.max_steps is not None else 1 << 62

        closure = ObjClosure(proto)
        track(closure)
        self.closure = closure
        push(closure)
        code = proto.code
        consts = proto.constants
        ip = 0
        base = len(stack) - 1

        try:
            while True:
                op = code[ip]
                ip += 1

                # The tests below form a search tree over the opcode number.
                # opcodes.py numbers the instructions by how often they run, so
                # the common ones are found after very few comparisons.
                if op < 4:
                    if op < 2:
                        if op == GET_LOCAL:
                            push(stack[base + code[ip]])
                            ip += 1
                        else:  # GET_LOCAL2
                            push(stack[base + code[ip]])
                            push(stack[base + code[ip + 1]])
                            ip += 2
                    elif op == ADD:
                        b = pop()
                        a = stack[-1]
                        ta = type(a)
                        tb = type(b)
                        if (ta is int or ta is float) and (tb is int or tb is float):
                            stack[-1] = a + b
                        elif ta is str and tb is str:
                            if len(a) + len(b) > MAX_STRING:
                                raise EmberRuntimeError(E_STR_LONG)
                            stack[-1] = a + b
                        else:
                            raise EmberRuntimeError(E_ADD)
                    else:  # GET_GLOBAL
                        value = globals_[code[ip]]
                        if value is UNDEFINED:
                            name = self.table.names[code[ip]]
                            raise EmberRuntimeError(E_UNDEF_GLOBAL.format(name=name))
                        ip += 1
                        push(value)

                elif op < 12:
                    if op < 8:
                        if op == RETURN:
                            result = pop()
                            if open_upvalues:
                                self._close_upvalues(base)
                            del stack[base:]
                            if not frames:
                                self.closure = None
                                return
                            closure, ip, base = frames.pop()
                            self.closure = closure
                            code = closure.function.code
                            consts = closure.function.constants
                            push(result)
                            continue

                        # CALL, INVOKE and SUPER_INVOKE each work out what is being
                        # called, then share the code that starts the call.
                        if op == CALL:
                            argc = code[ip]
                            ip += 1
                            callee = stack[-argc - 1]
                        elif op == INVOKE:
                            name = consts[code[ip]]
                            argc = code[ip + 1]
                            ip += 2
                            receiver = stack[-argc - 1]
                            if type(receiver) is not ObjInstance:
                                ip -= 1  # report at the method name, not the '('
                                raise EmberRuntimeError(E_GET_TARGET)
                            if name in receiver.fields:  # a function stored in a field
                                callee = receiver.fields[name]
                                stack[-argc - 1] = callee
                            else:
                                callee = receiver.klass.methods.get(name)
                                if callee is None:
                                    ip -= 1
                                    raise EmberRuntimeError(E_NO_PROPERTY.format(name=name))
                        else:  # SUPER_INVOKE
                            name = consts[code[ip]]
                            argc = code[ip + 1]
                            ip += 2
                            callee = pop().methods.get(name)
                            if callee is None:
                                ip -= 1
                                raise EmberRuntimeError(E_NO_PROPERTY.format(name=name))

                        kind = type(callee)
                        if kind is not ObjClosure:
                            if kind is ObjBoundMethod:
                                stack[-argc - 1] = callee.receiver
                                callee = callee.method
                            elif kind is ObjClass:
                                instance = ObjInstance(callee)
                                track(instance)  # the class is on the stack: safe
                                stack[-argc - 1] = instance
                                callee = callee.init
                                if callee is None:
                                    if argc:
                                        raise EmberRuntimeError(E_ARITY.format(want=0, got=argc))
                                    continue
                            elif kind is NativeFn:
                                if argc != callee.arity:
                                    message = E_ARITY.format(want=callee.arity, got=argc)
                                    raise EmberRuntimeError(message)
                                first = len(stack) - argc
                                result = callee.fn(stack[first:])
                                del stack[first - 1 :]
                                push(result)
                                continue
                            else:
                                raise EmberRuntimeError(E_NOT_CALLABLE)
                        function = callee.function
                        if argc != function.arity:
                            raise EmberRuntimeError(E_ARITY.format(want=function.arity, got=argc))
                        if len(frames) >= FRAMES_MAX:
                            raise EmberRuntimeError(E_STACK)
                        budget -= 1
                        if budget < 0:
                            raise StepLimitExceeded("step limit exceeded")
                        frames.append((closure, ip, base))
                        closure = callee
                        self.closure = callee
                        code = function.code
                        consts = function.constants
                        ip = 0
                        base = len(stack) - argc - 1
                    elif op < 10:
                        if op == GET_LOCAL_CONST:
                            push(stack[base + code[ip]])
                            push(consts[code[ip + 1]])
                            ip += 2
                        else:  # SUB_CONST
                            b = consts[code[ip]]
                            ip += 1
                            a = stack[-1]
                            ta = type(a)
                            tb = type(b)
                            if (ta is int or ta is float) and (tb is int or tb is float):
                                stack[-1] = a - b
                            else:
                                raise EmberRuntimeError(E_NUMBERS.format(op="-"))
                    elif op == SET_LOCAL_POP:
                        stack[base + code[ip]] = pop()
                        ip += 1
                    else:  # MUL
                        b = pop()
                        a = stack[-1]
                        ta = type(a)
                        tb = type(b)
                        if (ta is int or ta is float) and (tb is int or tb is float):
                            stack[-1] = a * b
                        else:
                            raise EmberRuntimeError(E_NUMBERS.format(op="*"))

                elif op < 28:
                    if op < 20:
                        if op < 16:
                            if op < 14:
                                if op == JUMP_IF_NOT_LT:
                                    b = pop()
                                    a = pop()
                                    ta = type(a)
                                    tb = type(b)
                                    if (
                                        (ta is int or ta is float) and (tb is int or tb is float)
                                    ) or (ta is str and tb is str):
                                        if a < b:
                                            ip += 1
                                        else:
                                            ip = code[ip]
                                    else:
                                        raise EmberRuntimeError(E_COMPARE.format(op="<"))
                                else:  # POP
                                    pop()
                            elif op == GET_LOCAL_FIELD:
                                obj = stack[base + code[ip]]
                                name = consts[code[ip + 1]]
                                ip += 2
                                if type(obj) is not ObjInstance:
                                    raise EmberRuntimeError(E_GET_TARGET)
                                try:
                                    push(obj.fields[name])
                                except KeyError:
                                    push(obj)  # keep it reachable while the method is bound
                                    stack[-1] = self._bind(obj, name)
                            else:  # SET_FIELD
                                value = pop()
                                obj = stack[-1]
                                if type(obj) is not ObjInstance:
                                    raise EmberRuntimeError(E_SET_TARGET)
                                obj.fields[consts[code[ip]]] = value
                                ip += 1
                                stack[-1] = value
                        elif op < 18:
                            if op == ADD_CONST:
                                b = consts[code[ip]]
                                ip += 1
                                a = stack[-1]
                                ta = type(a)
                                tb = type(b)
                                if (ta is int or ta is float) and (tb is int or tb is float):
                                    stack[-1] = a + b
                                elif ta is str and tb is str:
                                    if len(a) + len(b) > MAX_STRING:
                                        raise EmberRuntimeError(E_STR_LONG)
                                    stack[-1] = a + b
                                else:
                                    raise EmberRuntimeError(E_ADD)
                            else:  # LOOP
                                budget -= 1
                                if budget < 0:
                                    raise StepLimitExceeded("step limit exceeded")
                                ip = code[ip]
                        elif op == CONST:
                            push(consts[code[ip]])
                            ip += 1
                        else:  # GET_INDEX
                            index = pop()
                            obj = stack[-1]
                            kind = type(obj)
                            if kind is ObjList:
                                obj = obj.items
                            elif kind is not str:
                                raise EmberRuntimeError(E_INDEX_TARGET)
                            if type(index) is not int:
                                raise EmberRuntimeError(E_INDEX_TYPE)
                            if index < 0 or index >= len(obj):
                                message = E_INDEX_RANGE.format(index=index, length=len(obj))
                                raise EmberRuntimeError(message)
                            stack[-1] = obj[index]
                    elif op < 24:
                        if op < 22:
                            if op == JUMP_IF_NOT_EQ:
                                b = pop()
                                a = pop()
                                if type(a) is bool or type(b) is bool:
                                    same = a is b
                                else:
                                    same = a == b
                                if same:
                                    ip += 1
                                else:
                                    ip = code[ip]
                            else:  # GET_FIELD
                                obj = stack[-1]
                                name = consts[code[ip]]
                                ip += 1
                                if type(obj) is not ObjInstance:
                                    raise EmberRuntimeError(E_GET_TARGET)
                                try:
                                    stack[-1] = obj.fields[name]
                                except KeyError:
                                    stack[-1] = self._bind(obj, name)
                        elif op == SET_FIELD_POP:
                            value = pop()
                            obj = pop()
                            if type(obj) is not ObjInstance:
                                raise EmberRuntimeError(E_SET_TARGET)
                            obj.fields[consts[code[ip]]] = value
                            ip += 1
                        else:  # INC_LOCAL
                            a = stack[base + code[ip]]
                            b = consts[code[ip + 1]]
                            ta = type(a)
                            tb = type(b)
                            if (ta is int or ta is float) and (tb is int or tb is float):
                                stack[base + code[ip]] = a + b
                            elif ta is str and tb is str:
                                if len(a) + len(b) > MAX_STRING:
                                    ip += 2
                                    raise EmberRuntimeError(E_STR_LONG)
                                stack[base + code[ip]] = a + b
                            else:
                                ip += 2
                                raise EmberRuntimeError(E_ADD)
                            ip += 2
                    elif op < 26:
                        if op == JUMP_IF_NOT_LT_LOCALS:
                            a = stack[base + code[ip + 1]]
                            b = stack[base + code[ip + 2]]
                            ta = type(a)
                            tb = type(b)
                            if ((ta is int or ta is float) and (tb is int or tb is float)) or (
                                ta is str and tb is str
                            ):
                                if a < b:
                                    ip += 3
                                else:
                                    ip = code[ip]
                            else:
                                ip += 3
                                raise EmberRuntimeError(E_COMPARE.format(op="<"))
                        else:  # POP_JUMP_IF_FALSE
                            a = pop()
                            if a is None or a is False:
                                ip = code[ip]
                            else:
                                ip += 1
                    elif op == SUB:
                        b = pop()
                        a = stack[-1]
                        ta = type(a)
                        tb = type(b)
                        if (ta is int or ta is float) and (tb is int or tb is float):
                            stack[-1] = a - b
                        else:
                            raise EmberRuntimeError(E_NUMBERS.format(op="-"))
                    else:  # SET_LOCAL
                        stack[base + code[ip]] = stack[-1]
                        ip += 1

                elif op < 44:
                    if op < 36:
                        if op < 32:
                            if op < 30:
                                if op == NIL:
                                    push(None)
                                else:  # DIV
                                    b = pop()
                                    a = stack[-1]
                                    ta = type(a)
                                    tb = type(b)
                                    if (ta is int or ta is float) and (tb is int or tb is float):
                                        stack[-1] = a / b
                                    else:
                                        raise EmberRuntimeError(E_NUMBERS.format(op="/"))
                            elif op == JUMP:
                                ip = code[ip]
                            else:  # LT
                                b = pop()
                                a = stack[-1]
                                ta = type(a)
                                tb = type(b)
                                if ((ta is int or ta is float) and (tb is int or tb is float)) or (
                                    ta is str and tb is str
                                ):
                                    stack[-1] = a < b
                                else:
                                    raise EmberRuntimeError(E_COMPARE.format(op="<"))
                        elif op == DEC_LOCAL:
                            a = stack[base + code[ip]]
                            b = consts[code[ip + 1]]
                            ip += 2
                            ta = type(a)
                            tb = type(b)
                            if (ta is int or ta is float) and (tb is int or tb is float):
                                stack[base + code[ip - 2]] = a - b
                            else:
                                raise EmberRuntimeError(E_NUMBERS.format(op="-"))
                        else:  # JUMP_IF_NOT_GE, JUMP_IF_NOT_GT, JUMP_IF_NOT_LE
                            b = pop()
                            a = pop()
                            ta = type(a)
                            tb = type(b)
                            if not (
                                ((ta is int or ta is float) and (tb is int or tb is float))
                                or (ta is str and tb is str)
                            ):
                                symbol = _JUMP_SYMBOLS[op]
                                raise EmberRuntimeError(E_COMPARE.format(op=symbol))
                            if op == JUMP_IF_NOT_GE:
                                holds = a >= b
                            elif op == JUMP_IF_NOT_GT:
                                holds = a > b
                            else:
                                holds = a <= b
                            if holds:
                                ip += 1
                            else:
                                ip = code[ip]
                    elif op < 40:
                        if op == GET_UPVALUE:
                            upvalue = closure.upvalues[code[ip]]
                            ip += 1
                            slot = upvalue.slot
                            push(stack[slot] if slot >= 0 else upvalue.value)
                        elif op == SET_UPVALUE:
                            upvalue = closure.upvalues[code[ip]]
                            ip += 1
                            slot = upvalue.slot
                            if slot >= 0:
                                stack[slot] = stack[-1]
                            else:
                                upvalue.value = stack[-1]
                        elif op == SET_INDEX:
                            value = pop()
                            index = pop()
                            obj = stack[-1]
                            if type(obj) is not ObjList:
                                raise EmberRuntimeError(E_INDEX_SET)
                            if type(index) is not int:
                                raise EmberRuntimeError(E_INDEX_TYPE)
                            if index < 0 or index >= len(obj.items):
                                message = E_INDEX_RANGE.format(index=index, length=len(obj.items))
                                raise EmberRuntimeError(message)
                            obj.items[index] = value
                            stack[-1] = value
                        else:  # POPN
                            del stack[len(stack) - code[ip] :]
                            ip += 1
                    elif op == EQ:
                        b = pop()
                        a = stack[-1]
                        if type(a) is bool or type(b) is bool:
                            stack[-1] = a is b
                        else:
                            stack[-1] = a == b
                    elif op == TRUE:
                        push(True)
                    elif op == FALSE:
                        push(False)
                    else:  # NOT
                        a = stack[-1]
                        stack[-1] = a is None or a is False

                # Everything below is rare enough that a plain chain is fine.
                elif op == MOD:
                    b = pop()
                    a = stack[-1]
                    ta = type(a)
                    tb = type(b)
                    if (ta is int or ta is float) and (tb is int or tb is float):
                        stack[-1] = a % b
                    else:
                        raise EmberRuntimeError(E_NUMBERS.format(op="%"))
                elif op == NE:
                    b = pop()
                    a = stack[-1]
                    if type(a) is bool or type(b) is bool:
                        stack[-1] = a is not b
                    else:
                        stack[-1] = not a == b
                elif op <= GE:  # LE, GT, GE
                    b = pop()
                    a = stack[-1]
                    ta = type(a)
                    tb = type(b)
                    if not (
                        ((ta is int or ta is float) and (tb is int or tb is float))
                        or (ta is str and tb is str)
                    ):
                        raise EmberRuntimeError(E_COMPARE.format(op=_COMPARE_SYMBOLS[op]))
                    if op == LE:
                        stack[-1] = a <= b
                    elif op == GT:
                        stack[-1] = a > b
                    else:
                        stack[-1] = a >= b
                elif op == NEG:
                    a = stack[-1]
                    if type(a) is not int and type(a) is not float:
                        raise EmberRuntimeError(E_NEGATE)
                    stack[-1] = -a
                elif op == POP_JUMP_IF_TRUE:
                    a = pop()
                    if a is None or a is False:
                        ip += 1
                    else:
                        ip = code[ip]
                elif op == JUMP_IF_FALSE_OR_POP:
                    a = stack[-1]
                    if a is None or a is False:
                        ip = code[ip]
                    else:
                        pop()
                        ip += 1
                elif op == JUMP_IF_TRUE_OR_POP:
                    a = stack[-1]
                    if a is None or a is False:
                        pop()
                        ip += 1
                    else:
                        ip = code[ip]
                elif op == SET_GLOBAL:
                    if globals_[code[ip]] is UNDEFINED:
                        name = self.table.names[code[ip]]
                        raise EmberRuntimeError(E_UNDEF_GLOBAL.format(name=name))
                    globals_[code[ip]] = stack[-1]
                    ip += 1
                elif op == DEFINE_GLOBAL:
                    globals_[code[ip]] = pop()
                    ip += 1
                elif op == BIND_CALLEE:
                    # The unfused half of INVOKE: swap the receiver (under the
                    # arguments) for the thing to call. CALL follows.
                    name = consts[code[ip]]
                    argc = code[ip + 1]
                    ip += 2
                    receiver = stack[-argc - 1]
                    if type(receiver) is not ObjInstance:
                        raise EmberRuntimeError(E_GET_TARGET)
                    if name in receiver.fields:
                        stack[-argc - 1] = receiver.fields[name]
                    else:
                        stack[-argc - 1] = self._bind(receiver, name)
                elif op == CLOSURE:
                    function = consts[code[ip]]
                    ip += 1
                    new_closure = ObjClosure(function)
                    track(new_closure)
                    # On the stack before its upvalues are captured: capturing can
                    # allocate, and so collect, and the closure must be a root by then.
                    push(new_closure)
                    captured = new_closure.upvalues
                    for is_local, index in function.upvalues:
                        if is_local:
                            captured.append(self._capture(base + index))
                        else:
                            captured.append(closure.upvalues[index])
                elif op == CLOSE_UPVALUE:
                    self._close_upvalues(len(stack) - 1)
                    pop()
                elif op == CLASS:
                    klass = ObjClass(consts[code[ip]])
                    ip += 1
                    track(klass)
                    push(klass)
                elif op == INHERIT:
                    klass = pop()
                    parent = stack[-1]
                    if type(parent) is not ObjClass:
                        raise EmberRuntimeError(E_SUPERCLASS)
                    klass.superclass = parent
                    klass.methods.update(parent.methods)
                    klass.init = parent.init
                elif op == METHOD:
                    name = consts[code[ip]]
                    ip += 1
                    method = pop()
                    klass = stack[-1]
                    klass.methods[name] = method
                    if name == "init":
                        klass.init = method
                elif op == BUILD_LIST:
                    count = code[ip]
                    ip += 1
                    new_list = ObjList()
                    if fault_list:
                        # Planted bug: the elements leave the stack, and only then
                        # is the list allocated. A collection in between frees them.
                        first = len(stack) - count
                        new_list.items = stack[first:]
                        del stack[first:]
                        track(new_list)
                    else:
                        track(new_list)
                        first = len(stack) - count
                        new_list.items = stack[first:]
                        del stack[first:]
                    push(new_list)
                elif op == PRINT:
                    self.write(stringify(pop()) + "\n")
                elif op == RANGE_CHECK:
                    if type(stack[-1]) is not int or type(stack[-2]) is not int:
                        raise EmberRuntimeError(E_RANGE)
                else:
                    raise InternalError(f"unknown opcode {op}")

        except EmberRuntimeError as err:
            raise self._failure(err.message, closure, ip) from None
        except ZeroDivisionError:
            raise self._failure(E_DIV_ZERO, closure, ip) from None
        except OverflowError:  # for example a huge integer turned into a float
            raise self._failure(E_NUM_RANGE, closure, ip) from None
        except (StepLimitExceeded, InternalError):
            self.reset()
            raise
        except Exception as err:
            # Anything else is a bug in the VM itself (or a planted one): for
            # example touching an object the collector has already freed.
            self.reset()
            raise InternalError(f"{type(err).__name__}: {err}") from err
