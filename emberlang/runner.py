"""Glue: source text in, a running program out.

``Session`` keeps one engine alive across several pieces of source (that is
what the REPL needs); ``run_source`` is the one-shot version.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass

from . import syntax as S
from .bytecode import FunctionProto
from .compiler import CompileOptions, compile_program
from .lexer import tokenize
from .parser import parse
from .resolver import GlobalTable, resolve
from .treewalk import Interpreter
from .vm import VM

#: The tree-walker recurses once or twice per level of the syntax tree, per
#: nested call. Python's default limit of 1000 is too small for that.
_RECURSION_LIMIT = 60_000


@dataclass(frozen=True)
class Options:
    """How to run a program."""

    engine: str = "vm"  # "vm" or "tree"
    fold: bool = True
    peephole: bool = True
    superinstructions: bool = True
    gc_stress: bool = False
    max_steps: int | None = None

    def compile_options(self) -> CompileOptions:
        return CompileOptions(self.fold, self.peephole, self.superinstructions)


def front_end(source: str, table: GlobalTable, repl: bool = False) -> list[S.Node]:
    """Lex, parse and resolve. On failure the global table is left as it was."""
    mark = table.snapshot()
    try:
        stmts = parse(tokenize(source), repl)
        resolve(stmts, table, repl)
    except Exception:
        table.restore(mark)
        raise
    return stmts


def compile_source(
    source: str, options: Options | None = None, table: GlobalTable | None = None
) -> FunctionProto:
    """Compile source text to bytecode without running it."""
    options = options or Options()
    stmts = front_end(source, table or GlobalTable())
    return compile_program(stmts, options.compile_options())


class Session:
    """One engine plus its global variables, reusable for many inputs."""

    def __init__(
        self, options: Options | None = None, write: Callable[[str], object] | None = None
    ):
        self.options = options or Options()
        self.write = write or sys.stdout.write
        self.table = GlobalTable()
        self.vm: VM | None = None
        self.interpreter: Interpreter | None = None
        if self.options.engine == "vm":
            self.vm = VM(self.table, self.write, self.options.gc_stress, self.options.max_steps)
        elif self.options.engine == "tree":
            self.interpreter = Interpreter(self.table, self.write, self.options.max_steps)
        else:
            raise ValueError(f"unknown engine {self.options.engine!r}")

    def reset(self) -> None:
        """Clear any half-finished run (after Ctrl-C). Globals are kept."""
        if self.vm is not None:
            self.vm.reset()
        else:
            self.interpreter.depth = 0

    def run(self, source: str, repl: bool = False) -> None:
        """Compile and run. Raises CompileError, EmberRuntimeError or StepLimitExceeded."""
        if sys.getrecursionlimit() < _RECURSION_LIMIT:
            sys.setrecursionlimit(_RECURSION_LIMIT)
        stmts = front_end(source, self.table, repl)
        if self.vm is not None:
            self.vm.run(compile_program(stmts, self.options.compile_options()))
        else:
            self.interpreter.run(stmts)


def run_source(
    source: str, options: Options | None = None, write: Callable[[str], object] | None = None
) -> Session:
    """Run a whole program once. Returns the session (useful for GC statistics)."""
    session = Session(options, write)
    session.run(source)
    return session
