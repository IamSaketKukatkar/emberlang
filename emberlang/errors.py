"""Error types, the shared runtime error messages, and the caret renderer.

Both engines (the tree-walking interpreter and the bytecode VM) must report a
failing program in exactly the same way, because the differential fuzzer
compares the error message and its line and column as well as the output.
Keeping every message in this one file is what makes that possible.
"""

from __future__ import annotations

# --- limits shared by both engines ------------------------------------------

#: Deepest chain of nested calls before "stack overflow".
FRAMES_MAX = 200
#: Longest string a program may build (in characters).
MAX_STRING = 1 << 24
#: Lists nested deeper than this print as ``[...]``.
MAX_PRINT_DEPTH = 32

# --- runtime error messages ---------------------------------------------------

E_ADD = "operands of '+' must be two numbers or two strings"
E_NUMBERS = "operands of '{op}' must be numbers"
E_COMPARE = "operands of '{op}' must be two numbers or two strings"
E_NEGATE = "operand of '-' must be a number"
E_DIV_ZERO = "division by zero"
E_NUM_RANGE = "number is out of range"
E_STR_LONG = "string is too long"
E_INT_PRINT = "integer is too large to turn into text"
E_NOT_CALLABLE = "only functions and classes can be called"
E_ARITY = "expected {want} arguments but got {got}"
E_STACK = "stack overflow (too many nested calls)"
E_UNDEF_GLOBAL = "global '{name}' is used before it is defined"
E_NO_PROPERTY = "undefined property '{name}'"
E_GET_TARGET = "only instances have properties"
E_SET_TARGET = "only instances have fields"
E_SUPERCLASS = "a class can only inherit from another class"
E_INDEX_TARGET = "only lists and strings can be indexed"
E_INDEX_TYPE = "index must be an integer"
E_INDEX_RANGE = "index {index} is out of range for length {length}"
E_INDEX_SET = "only lists support assignment by index"
E_RANGE = "range bounds must be integers"
E_LEN = "len() needs a string or a list"
E_PUSH = "push() needs a list as its first argument"
E_POP = "pop() needs a list"
E_POP_EMPTY = "pop() from an empty list"
E_FLOOR = "floor() needs a finite number"
E_SQRT = "sqrt() needs a number that is not negative"


class EmberError(Exception):
    """Base class for every error this package raises on purpose."""


class Diagnostic:
    """One compile-time problem: a message and where it is."""

    __slots__ = ("message", "line", "col")

    def __init__(self, message: str, line: int, col: int) -> None:
        self.message = message
        self.line = line
        self.col = col

    def __repr__(self) -> str:
        return f"Diagnostic({self.message!r}, {self.line}, {self.col})"


class CompileError(EmberError):
    """The source text is not a valid program. Carries one or more diagnostics."""

    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        super().__init__(diagnostics[0].message)
        self.diagnostics = list(diagnostics)


class EmberRuntimeError(EmberError):
    """The program did something illegal while running (for example 1 / 0)."""

    def __init__(self, message: str, line: int = 0, col: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col
        #: Call chain, innermost first: (function name, line). Only the VM fills it.
        self.trace: list[tuple[str, int]] = []


class StepLimitExceeded(EmberError):
    """The program used up its step budget (loop turns plus function calls)."""


class InternalError(EmberError):
    """A bug in this package, not in the user's program."""


def _printable(text: str) -> str:
    return "".join(ch if ch.isprintable() or ch == "\t" else "?" for ch in text)


def render(kind: str, message: str, line: int, col: int, source: str, filename: str) -> str:
    """Format an error with the offending source line and a caret under the column."""
    out = [f"{kind}: {message}"]
    if line <= 0:
        return out[0]
    out.append(f"  --> {filename}:{line}:{col}")
    lines = source.split("\n")
    if line <= len(lines):
        text = _printable(lines[line - 1].rstrip("\r"))
        start = 0
        if len(text) > 120:  # show a window around the column for very long lines
            start = max(0, min(col - 60, len(text) - 120))
            text = text[start : start + 120]
        gutter = str(line)
        blank = " " * len(gutter)
        lead = "".join("\t" if ch == "\t" else " " for ch in text[: max(0, col - 1 - start)])
        out.append(f" {blank} |")
        out.append(f" {gutter} | {text}")
        out.append(f" {blank} | {lead}^")
    return "\n".join(out)
