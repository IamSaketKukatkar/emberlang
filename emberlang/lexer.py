"""Lexer: turns source text into a list of tokens.

Every token remembers its line and column (both start at 1, columns count
characters) so later stages can point a caret at the exact place.
"""

from __future__ import annotations

from .errors import CompileError, Diagnostic

KEYWORDS = frozenset(
    {
        "and",
        "break",
        "class",
        "continue",
        "else",
        "false",
        "fn",
        "for",
        "if",
        "in",
        "let",
        "nil",
        "or",
        "print",
        "return",
        "super",
        "this",
        "true",
        "while",
    }
)

_TWO_CHAR = frozenset({"==", "!=", "<=", ">=", ".."})
_ONE_CHAR = frozenset("(){}[],.;+-*/%!=<>")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "0": "\0"}
_HEX = frozenset("0123456789abcdefABCDEF")

#: Longest number literal accepted, in characters.
MAX_NUMBER_LENGTH = 300
#: Stop collecting errors after this many; the rest are usually noise.
MAX_ERRORS = 20


class Token:
    """One lexical unit.

    ``kind`` is the punctuation or keyword itself (``"("``, ``"while"``) or one
    of ``ident``, ``int``, ``float``, ``string``, ``eof``. ``value`` holds the
    parsed number or the unescaped string.
    """

    __slots__ = ("kind", "text", "value", "line", "col")

    def __init__(self, kind: str, text: str, value: object, line: int, col: int) -> None:
        self.kind = kind
        self.text = text
        self.value = value
        self.line = line
        self.col = col

    def __repr__(self) -> str:
        return f"Token({self.kind!r}, {self.text!r}, {self.line}:{self.col})"


def _is_digit(ch: str) -> bool:
    return "0" <= ch <= "9"


def _is_ident_start(ch: str) -> bool:
    return ch == "_" or "a" <= ch <= "z" or "A" <= ch <= "Z"


def tokenize(source: str) -> list[Token]:
    """Return the tokens of ``source``, ending with an ``eof`` token.

    Raises CompileError listing every lexical problem found (up to MAX_ERRORS).
    """
    tokens: list[Token] = []
    errors: list[Diagnostic] = []
    n = len(source)
    i = 0
    line = 1
    line_start = 0
    if source.startswith("﻿"):  # byte-order mark left by some Windows editors
        i = 1
        line_start = 1

    while i < n and len(errors) < MAX_ERRORS:
        ch = source[i]
        if ch == "\n":
            i += 1
            line += 1
            line_start = i
            continue
        if ch in " \t\r":
            i += 1
            continue
        col = i - line_start + 1
        nxt = source[i + 1] if i + 1 < n else ""

        if ch == "/" and nxt == "/":
            end = source.find("\n", i)
            i = n if end < 0 else end
            continue
        if ch == "/" and nxt == "*":
            end = source.find("*/", i + 2)
            if end < 0:
                errors.append(Diagnostic("this block comment is never closed", line, col))
                break
            last_newline = source.rfind("\n", i, end)
            if last_newline >= 0:
                line += source.count("\n", i, end)
                line_start = last_newline + 1
            i = end + 2
            continue

        if _is_digit(ch):
            j = i
            while j < n and _is_digit(source[j]):
                j += 1
            is_float = False
            if j + 1 < n and source[j] == "." and _is_digit(source[j + 1]):
                is_float = True
                j += 1
                while j < n and _is_digit(source[j]):
                    j += 1
            text = source[i:j]
            if len(text) > MAX_NUMBER_LENGTH:
                errors.append(Diagnostic("this number literal is too long", line, col))
            else:
                value = float(text) if is_float else int(text)
                tokens.append(Token("float" if is_float else "int", text, value, line, col))
            i = j
            continue

        if _is_ident_start(ch):
            j = i + 1
            while j < n and (_is_ident_start(source[j]) or _is_digit(source[j])):
                j += 1
            text = source[i:j]
            tokens.append(Token(text if text in KEYWORDS else "ident", text, None, line, col))
            i = j
            continue

        if ch == '"':
            i, value, problem = _string(source, i, n)
            if problem is not None:
                message, offset = problem
                errors.append(Diagnostic(message, line, offset - line_start + 1))
            else:
                tokens.append(Token("string", "", value, line, col))
            continue

        if ch + nxt in _TWO_CHAR:
            tokens.append(Token(ch + nxt, ch + nxt, None, line, col))
            i += 2
            continue
        if ch in _ONE_CHAR:
            tokens.append(Token(ch, ch, None, line, col))
            i += 1
            continue

        errors.append(Diagnostic(f"unexpected character {ch!r}", line, col))
        i += 1

    if errors:
        raise CompileError(errors)
    tokens.append(Token("eof", "", None, line, n - line_start + 1))
    return tokens


def _string(source: str, start: int, n: int) -> tuple[int, str, tuple[str, int] | None]:
    """Scan a string literal that opens at ``start``.

    Returns (index after the literal, its value, problem). ``problem`` is None
    or (message, index of the offending character). Strings may not span lines.
    """
    parts: list[str] = []
    i = start + 1
    while i < n:
        ch = source[i]
        if ch == '"':
            return i + 1, "".join(parts), None
        if ch == "\n":
            break
        if ch != "\\":
            parts.append(ch)
            i += 1
            continue
        esc = source[i + 1] if i + 1 < n else ""
        if esc in _ESCAPES:
            parts.append(_ESCAPES[esc])
            i += 2
            continue
        if esc == "u" and source[i + 2 : i + 3] == "{":
            close = source.find("}", i + 3, i + 10)
            digits = source[i + 3 : close] if close > 0 else ""
            code = int(digits, 16) if digits and all(d in _HEX for d in digits) else -1
            # Surrogates are not characters; they cannot be written out as UTF-8.
            if 0 <= code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF:
                parts.append(chr(code))
                i = close + 1
                continue
        # Skip to the end of the literal so one bad escape gives one error.
        end = i + 2
        while end < n and source[end] not in '"\n':
            end += 2 if source[end] == "\\" else 1
        end = min(end, n)
        after = end + 1 if end < n and source[end] == '"' else end
        return after, "", ("unknown escape sequence in string", i)
    return i, "", ("this string is never closed", start)
