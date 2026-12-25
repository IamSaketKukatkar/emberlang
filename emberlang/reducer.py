"""Shrinks a failing program to something small enough to read.

A fuzzer finding is typically 60 lines of nonsense. Before anyone looks at it,
this module deletes as much as it can while the program still fails in the
way the caller cares about. It knows one thing about the language: a line
ending in ``{`` opens a block that ends at the matching ``}`` line, so it can
remove a whole block (or just the wrapper around one) in a single step.
"""

from __future__ import annotations

from collections.abc import Callable


def _block_end(lines: list[str], start: int) -> int | None:
    """Index of the line that closes the block opened on line ``start``."""
    depth = 0
    for index in range(start, len(lines)):
        depth += lines[index].count("{") - lines[index].count("}")
        if depth <= 0:
            return index if index > start else None
    return None


def reduce_source(source: str, still_fails: Callable[[str], bool], max_attempts: int = 3000) -> str:
    """Return a smaller program for which ``still_fails`` is still true.

    ``still_fails`` must be true for ``source`` itself. The result is not
    guaranteed to be minimal; the search stops after ``max_attempts`` tries.
    """
    lines = source.splitlines()
    attempts = 0

    def attempt(candidate: list[str]) -> bool:
        nonlocal attempts
        attempts += 1
        return bool(candidate) and still_fails("\n".join(candidate) + "\n")

    progress = True
    while progress and attempts < max_attempts:
        progress = False
        index = len(lines) - 1
        while index >= 0 and attempts < max_attempts:
            if index >= len(lines):
                index = len(lines) - 1
                continue
            end = _block_end(lines, index) if lines[index].rstrip().endswith("{") else None
            candidates = []
            if end is not None:
                candidates.append(lines[:index] + lines[end + 1 :])  # drop the whole block
                candidates.append(lines[:index] + lines[index + 1 : end] + lines[end + 1 :])
            else:
                candidates.append(lines[:index] + lines[index + 1 :])
            for candidate in candidates:
                if attempt(candidate):
                    lines = candidate
                    progress = True
                    break
            index -= 1
    return "\n".join(lines) + "\n"
