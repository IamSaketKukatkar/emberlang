"""The interactive prompt."""

from __future__ import annotations

from collections.abc import Callable

from .errors import (
    CompileError,
    EmberRuntimeError,
    InternalError,
    StepLimitExceeded,
    render,
)
from .runner import Session

_HELP = """Type Ember code and press Enter. A bare expression prints its value.
An unfinished statement (an open '{', for example) continues on the next line;
an empty line cancels it.
  .help   this text
  .stats  garbage collector statistics (VM engine only)
  .quit   leave (Ctrl-D also works)"""


def needs_more_input(err: CompileError) -> bool:
    """True if the only problem is that the text stops too early."""
    first = err.diagnostics[0].message
    return "end of file" in first or "block comment is never closed" in first


def report(err: Exception, source: str, filename: str) -> str:
    """Turn any error from a run into the text shown to the user."""
    if isinstance(err, CompileError):
        return "\n".join(
            render("error", d.message, d.line, d.col, source, filename) for d in err.diagnostics
        )
    if isinstance(err, EmberRuntimeError):
        text = render("runtime error", err.message, err.line, err.col, source, filename)
        callers = err.trace[1:]
        for name, line in callers[:8]:
            text += f"\n  called from {name} (line {line})"
        if len(callers) > 8:
            text += f"\n  ... and {len(callers) - 8} more calls"
        return text
    if isinstance(err, StepLimitExceeded):
        return "error: the program was stopped because it reached the step limit"
    if isinstance(err, InternalError):
        return f"internal error (this is a bug in ember, not in your program): {err}"
    raise err


def repl(
    session: Session,
    read: Callable[[str], str] = input,
    show: Callable[[str], object] = print,
) -> int:
    """Run the prompt until end of input. Returns the process exit code."""
    show("ember REPL. Type .help for help, .quit to leave.")
    pending = ""
    while True:
        try:
            line = read("...> " if pending else "ember> ")
        except EOFError:
            show("")
            return 0
        except KeyboardInterrupt:
            show("\n(input cancelled)")
            pending = ""
            continue
        if not pending:
            command = line.strip()
            if command in (".quit", ".exit"):
                return 0
            if command == ".help":
                show(_HELP)
                continue
            if command == ".stats":
                if session.vm is None:
                    show("the tree-walking engine has no collector of its own")
                else:
                    show(", ".join(f"{k}: {v}" for k, v in session.vm.heap.stats().items()))
                continue
            if not command:
                continue
        elif not line.strip():
            pending = ""
            show("(input cancelled)")
            continue
        source = pending + line
        try:
            session.run(source, repl=True)
        except CompileError as err:
            if needs_more_input(err):
                pending = source + "\n"
                continue
            show(report(err, source, "<repl>"))
        except (EmberRuntimeError, StepLimitExceeded, InternalError) as err:
            show(report(err, source, "<repl>"))
        except KeyboardInterrupt:
            session.reset()
            show("\n(interrupted)")
        pending = ""
