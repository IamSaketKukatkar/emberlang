"""Deliberate bugs that can be switched on to test the fuzzer.

A fuzzer that reports "no mismatches" is only worth something if it would have
noticed a real bug. Each name below turns on one realistic mistake in the
compiler, the optimiser or the garbage collector. The test suite (and
``ember fuzz --plant NAME``) switches them on one at a time and checks that
the differential fuzzer catches every one.

Nothing here is active unless a test or the ``--plant`` flag asks for it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

#: name -> one-line description of the mistake.
FAULTS = {
    "fold-sub-swap": "constant folder computes b - a instead of a - b",
    "fold-int-div": "constant folder divides two integers with whole-number division",
    "peephole-not-jump": "peephole drops a 'not' before a conditional jump without flipping it",
    "super-le-as-lt": "superinstruction pass fuses '<=' + jump into the '<' compare-and-jump",
    "loop-no-close": "compiler forgets to close a captured 'for' variable at the end of each turn",
    "break-no-pop": "compiler forgets to pop the loop body's locals on 'break'",
    "gc-skip-upvalues": "collector does not trace the variables a closure captured",
    "gc-skip-fields": "collector does not trace the fields of an instance",
    "gc-skip-globals": "collector does not treat global variables as roots",
    "gc-list-early-pop": "VM pops list elements off the stack before allocating the list",
}

_active: frozenset[str] = frozenset()


def enabled(name: str) -> bool:
    return name in _active


@contextmanager
def planted(name: str) -> Iterator[None]:
    """Switch one planted bug on for the duration of a ``with`` block."""
    global _active
    if name not in FAULTS:
        raise ValueError(f"unknown planted bug {name!r}")
    previous = _active
    _active = previous | {name}
    try:
        yield
    finally:
        _active = previous
