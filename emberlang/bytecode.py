"""The compiled form of a program: instructions and function prototypes."""

from __future__ import annotations

from . import opcodes as op


class Instr:
    """One instruction before assembly. ``pos`` is (line, col); ``pos2``, when
    set, is a second position attached to the first operand (INVOKE needs two)."""

    __slots__ = ("op", "args", "pos", "pos2")

    def __init__(self, opcode: int, args: list[int], pos: tuple[int, int], pos2=None) -> None:
        self.op = opcode
        self.args = args
        self.pos = pos
        self.pos2 = pos2

    def __repr__(self) -> str:
        return f"Instr({op.NAMES[self.op]}, {self.args})"


class FunctionProto:
    """A compiled function. Immutable once built; closures share it."""

    __slots__ = ("name", "arity", "kind", "code", "constants", "positions", "upvalues")

    def __init__(self, name: str | None, arity: int, kind: str) -> None:
        self.name = name
        self.arity = arity
        self.kind = kind
        self.code: list[int] = []
        self.constants: list[object] = []
        self.positions: list[tuple[int, int]] = []
        #: For each captured variable: (True, slot in the enclosing function)
        #: or (False, index into the enclosing function's own upvalues).
        self.upvalues: list[tuple[bool, int]] = []


def assemble(instrs: list[Instr], proto: FunctionProto) -> None:
    """Flatten instructions into ``proto.code`` and resolve jump targets to offsets."""
    offsets: list[int] = []
    offset = 0
    for instr in instrs:
        offsets.append(offset)
        offset += 1 + len(instr.args)
    offsets.append(offset)
    code: list[int] = []
    positions: list[tuple[int, int]] = []
    for instr in instrs:
        code.append(instr.op)
        positions.append(instr.pos)
        for number, arg in enumerate(instr.args):
            is_target = number == 0 and instr.op in op.JUMPS
            code.append(offsets[arg] if is_target else arg)
            positions.append(instr.pos2 if number == 0 and instr.pos2 else instr.pos)
    proto.code = code
    proto.positions = positions
