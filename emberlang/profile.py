"""Counting how many instructions a program executes, per opcode.

Wall-clock time depends on what else the machine is doing. The number of
instructions executed does not: it is exactly the same on every run, so it is
the honest way to say what an optimisation saved.

The VM's main loop has no counter in it, because one extra line there would
slow every program down. Instead this module makes a second copy of the loop
with the counting line added: it reads the source of ``VM.run``, inserts one
statement after the instruction fetch, and compiles the result. The only text
ever compiled is this package's own source code.
"""

from __future__ import annotations

import inspect
import textwrap
from collections.abc import Callable

from . import opcodes
from . import vm as vm_module
from .runner import Options, Session

_FETCH = "op = code[ip]\n"
_counting_run: Callable | None = None
_counts: list[int] = [0] * len(opcodes.NAMES)


def _build_counting_run() -> Callable:
    source = textwrap.dedent(inspect.getsource(vm_module.VM.run))
    if source.count(_FETCH) != 1:
        raise RuntimeError("the VM loop no longer has exactly one instruction fetch")
    at = source.index(_FETCH)
    indent = source[source.rfind("\n", 0, at) + 1 : at]
    source = source.replace(_FETCH, _FETCH + indent + "_counts[op] += 1\n")
    namespace = dict(vars(vm_module))
    namespace["_counts"] = _counts
    # Compiles our own VM.run with one added line; no outside input is involved.
    exec(compile(source, "<counting copy of VM.run>", "exec"), namespace)  # noqa: S102  # nosec B102
    return namespace["run"]


def count_instructions(
    source: str, options: Options | None = None, write: Callable[[str], object] | None = None
) -> dict[str, int]:
    """Run ``source`` on the VM and return {opcode name: times executed}.

    Raises whatever the program raises (compile or runtime errors).
    """
    global _counting_run
    if _counting_run is None:
        _counting_run = _build_counting_run()
    for index in range(len(_counts)):
        _counts[index] = 0
    session = Session(options or Options(), write or (lambda text: None))
    session.vm.run = _counting_run.__get__(session.vm)  # type: ignore[method-assign]
    session.run(source)
    return {opcodes.NAMES[i]: n for i, n in enumerate(_counts) if n}
