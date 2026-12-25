"""Bytecode optimiser: a peephole pass and a superinstruction pass.

Both work on the compiler's instruction list (before it is flattened), where a
jump's operand is the *number* of the instruction it goes to. Each pass looks
at a small window of neighbouring instructions and may replace it. The one
rule that keeps this safe: a window is only rewritten if no jump lands in the
middle of it.

``peephole`` removes work (it never adds instruction kinds). ``fuse`` replaces
common pairs with a single superinstruction, which saves a trip through the
VM's dispatch loop, the most expensive part of an interpreter written in
Python.
"""

from __future__ import annotations

from collections.abc import Callable

from . import faults
from . import opcodes as op
from .bytecode import Instr

# A rule looks at instrs[i:] and returns (how many instructions it consumed,
# what to put in their place), or None if it does not apply.
Rule = Callable[[list["Instr"], int, set[int]], "tuple[int, list[Instr]] | None"]

#: Pushes with no side effect and no way to fail. Push-then-pop of these is dead.
_PURE_PUSHES = frozenset({op.CONST, op.NIL, op.TRUE, op.FALSE, op.GET_LOCAL, op.GET_UPVALUE})
_ENDS_BLOCK = frozenset({op.JUMP, op.LOOP, op.RETURN})


def _targets(instrs: list[Instr]) -> set[int]:
    return {instr.args[0] for instr in instrs if instr.op in op.JUMPS}


def _rewrite(instrs: list[Instr], rule: Rule) -> tuple[list[Instr], bool]:
    """Apply ``rule`` left to right once, then renumber every jump target."""
    targets = _targets(instrs)
    out: list[Instr] = []
    new_index = [0] * (len(instrs) + 1)
    changed = False
    i = 0
    while i < len(instrs):
        new_index[i] = len(out)
        result = rule(instrs, i, targets)
        if result is None:
            out.append(instrs[i])
            i += 1
            continue
        consumed, replacement = result
        for j in range(i + 1, i + consumed):
            new_index[j] = len(out)
        out.extend(replacement)
        i += consumed
        changed = True
    new_index[len(instrs)] = len(out)
    for instr in out:
        if instr.op in op.JUMPS:
            instr.args[0] = new_index[instr.args[0]]
    return out, changed


def _interior_free(i: int, count: int, targets: set[int]) -> bool:
    """True if no jump lands on instructions i+1 .. i+count-1."""
    return all(j not in targets for j in range(i + 1, i + count))


# --- peephole ----------------------------------------------------------------------


def _peephole_rule(instrs: list[Instr], i: int, targets: set[int]):
    a = instrs[i]
    b = instrs[i + 1] if i + 1 < len(instrs) else None

    # Everything after an unconditional jump or return, up to the next place a
    # jump lands, can never run.
    if a.op in _ENDS_BLOCK and b is not None and i + 1 not in targets:
        end = i + 1
        while end < len(instrs) and end not in targets:
            end += 1
        return end - i, [a]

    # A jump to the very next instruction does nothing.
    if a.op == op.JUMP and a.args[0] == i + 1:
        return 1, []

    if b is None or i + 1 in targets:
        return None

    # Push a value and throw it away: 'x;' as a statement.
    if a.op in _PURE_PUSHES and b.op == op.POP:
        return 2, []

    # 'if !c' : flip the jump instead of computing the 'not'.
    if a.op == op.NOT and b.op in (op.POP_JUMP_IF_FALSE, op.POP_JUMP_IF_TRUE):
        flipped = op.POP_JUMP_IF_TRUE if b.op == op.POP_JUMP_IF_FALSE else op.POP_JUMP_IF_FALSE
        if faults.enabled("peephole-not-jump"):
            flipped = b.op
        return 2, [Instr(flipped, list(b.args), b.pos)]

    # 'while true' : the test is known, so do not run it.
    if a.op == op.TRUE and b.op == op.POP_JUMP_IF_FALSE:
        return 2, []
    if a.op == op.FALSE and b.op == op.POP_JUMP_IF_FALSE:
        return 2, [Instr(op.JUMP, list(b.args), b.pos)]
    return None


def _thread_jumps(instrs: list[Instr]) -> bool:
    """A jump that lands on another unconditional jump goes straight to the end."""
    changed = False
    for instr in instrs:
        if instr.op not in op.JUMPS or instr.op == op.LOOP:
            continue
        target = instr.args[0]
        hops = 0
        while target < len(instrs) and instrs[target].op == op.JUMP and hops < 16:
            target = instrs[target].args[0]
            hops += 1
        if target != instr.args[0]:
            instr.args[0] = target
            changed = True
    return changed


def peephole(instrs: list[Instr]) -> list[Instr]:
    """Run the peephole rules until nothing changes (bounded, to be safe)."""
    for _ in range(8):
        threaded = _thread_jumps(instrs)
        instrs, changed = _rewrite(instrs, _peephole_rule)
        if not (threaded or changed):
            break
    return instrs


# --- superinstructions ---------------------------------------------------------------

_COMPARE_JUMPS = {
    op.LT: op.JUMP_IF_NOT_LT,
    op.LE: op.JUMP_IF_NOT_LE,
    op.GT: op.JUMP_IF_NOT_GT,
    op.GE: op.JUMP_IF_NOT_GE,
    op.EQ: op.JUMP_IF_NOT_EQ,
}


def _fuse_pairs(instrs: list[Instr], i: int, targets: set[int]):
    if i + 1 >= len(instrs) or i + 1 in targets:
        return None
    a, b = instrs[i], instrs[i + 1]

    # compare + conditional jump -> one compare-and-jump
    if a.op in _COMPARE_JUMPS and b.op == op.POP_JUMP_IF_FALSE:
        fused = _COMPARE_JUMPS[a.op]
        if a.op == op.LE and faults.enabled("super-le-as-lt"):
            fused = op.JUMP_IF_NOT_LT
        return 2, [Instr(fused, list(b.args), a.pos)]
    # constant + add/subtract -> add/subtract a constant
    if a.op == op.CONST and b.op in (op.ADD, op.SUB):
        return 2, [Instr(op.ADD_CONST if b.op == op.ADD else op.SUB_CONST, list(a.args), b.pos)]
    # look a method up + call it -> invoke (no bound-method object is created)
    if a.op == op.BIND_CALLEE and b.op == op.CALL:
        return 2, [Instr(op.INVOKE, list(a.args), b.pos, a.pos)]
    if a.op == op.GET_LOCAL:
        if b.op == op.GET_FIELD:
            return 2, [Instr(op.GET_LOCAL_FIELD, [a.args[0], b.args[0]], b.pos)]
        # Leave 'local, const, add' for the rule above: it saves more.
        after = instrs[i + 2].op if i + 2 < len(instrs) and i + 2 not in targets else -1
        if b.op == op.CONST and after not in (op.ADD, op.SUB):
            return 2, [Instr(op.GET_LOCAL_CONST, [a.args[0], b.args[0]], a.pos)]
        if b.op == op.GET_LOCAL:
            return 2, [Instr(op.GET_LOCAL2, [a.args[0], b.args[0]], a.pos)]
    if a.op == op.SET_LOCAL and b.op == op.POP:
        return 2, [Instr(op.SET_LOCAL_POP, list(a.args), a.pos)]
    if a.op == op.SET_FIELD and b.op == op.POP:
        return 2, [Instr(op.SET_FIELD_POP, list(a.args), a.pos)]
    if a.op == op.POP and b.op == op.POP:
        count = 2
        while i + count < len(instrs) and instrs[i + count].op == op.POP:
            if i + count in targets:
                break
            count += 1
        return count, [Instr(op.POPN, [count], a.pos)]
    return None


def _fuse_longer(instrs: list[Instr], i: int, targets: set[int]):
    """Second pass: join the results of the first pass into longer runs."""
    if i + 1 >= len(instrs) or i + 1 in targets:
        return None
    a, b = instrs[i], instrs[i + 1]
    # The test at the top of every 'for' loop: two locals, compare, jump.
    if a.op == op.GET_LOCAL2 and b.op == op.JUMP_IF_NOT_LT:
        return 2, [Instr(op.JUMP_IF_NOT_LT_LOCALS, [b.args[0], a.args[0], a.args[1]], b.pos)]
    # 'i = i + 1;' and 'i = i - 1;'
    if a.op == op.GET_LOCAL and b.op in (op.ADD_CONST, op.SUB_CONST):
        if i + 2 < len(instrs) and i + 2 not in targets:
            c = instrs[i + 2]
            if c.op == op.SET_LOCAL_POP and c.args[0] == a.args[0]:
                fused = op.INC_LOCAL if b.op == op.ADD_CONST else op.DEC_LOCAL
                return 3, [Instr(fused, [a.args[0], b.args[0]], b.pos)]
    return None


def fuse(instrs: list[Instr]) -> list[Instr]:
    """Replace common instruction sequences with superinstructions."""
    instrs, _ = _rewrite(instrs, _fuse_pairs)
    instrs, _ = _rewrite(instrs, _fuse_longer)
    return instrs
