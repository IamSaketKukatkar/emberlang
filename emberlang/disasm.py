"""Disassembler: prints bytecode in a form a person can read."""

from __future__ import annotations

from . import opcodes as op
from .bytecode import FunctionProto

_CONSTANT_OPERAND = {
    op.CONST: 0,
    op.ADD_CONST: 0,
    op.SUB_CONST: 0,
    op.GET_FIELD: 0,
    op.SET_FIELD: 0,
    op.SET_FIELD_POP: 0,
    op.INC_LOCAL: 1,
    op.DEC_LOCAL: 1,
    op.GET_LOCAL_CONST: 1,
    op.GET_LOCAL_FIELD: 1,
    op.INVOKE: 0,
    op.SUPER_INVOKE: 0,
    op.BIND_CALLEE: 0,
    op.CLASS: 0,
    op.METHOD: 0,
    op.CLOSURE: 0,
}


def _show(value: object) -> str:
    if isinstance(value, FunctionProto):
        return f"<fn {value.name}>" if value.name else "<fn>"
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    text = repr(value) if not isinstance(value, str) else '"' + value + '"'
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text if len(text) <= 40 else text[:37] + "..."


def disassemble(proto: FunctionProto, global_names: list[str] | None = None) -> str:
    """Listing of ``proto`` and, after it, of every function nested inside it."""
    lines: list[str] = []
    nested: list[FunctionProto] = []
    kind = "" if proto.kind == "script" else f" ({proto.kind}, {proto.arity} parameters)"
    lines.append(f"== {proto.name or '<fn>'}{kind} ==")
    code = proto.code
    ip = 0
    last_line = -1
    while ip < len(code):
        opcode = code[ip]
        count = op.OPERANDS[opcode]
        operands = code[ip + 1 : ip + 1 + count]
        line = proto.positions[ip][0]
        shown_line = f"{line:4d}" if line != last_line else "   |"
        last_line = line
        text = f"{ip:04d} {shown_line}  {op.NAMES[opcode]:<22}"
        text += " ".join(f"{value:<4d}" for value in operands)
        notes = []
        which = _CONSTANT_OPERAND.get(opcode)
        if which is not None:
            constant = proto.constants[operands[which]]
            notes.append(_show(constant))
            if isinstance(constant, FunctionProto):
                nested.append(constant)
        if opcode in op.JUMPS:
            notes.append(f"-> {operands[0]:04d}")
        if opcode in (op.GET_GLOBAL, op.SET_GLOBAL, op.DEFINE_GLOBAL) and global_names:
            notes.append(global_names[operands[0]])
        if opcode in op.SUPER:
            notes.append("[super]")
        if notes:
            text = f"{text.rstrip():<46}; " + " ".join(notes)
        lines.append(text.rstrip())
        ip += 1 + count
    if proto.upvalues:
        described = ", ".join(
            f"{'local slot' if is_local else 'outer capture'} {index}"
            for is_local, index in proto.upvalues
        )
        lines.append(f"captures: {described}")
    for inner in nested:
        lines.append("")
        lines.append(disassemble(inner, global_names))
    return "\n".join(lines)
