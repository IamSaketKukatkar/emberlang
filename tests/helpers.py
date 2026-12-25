"""Shared helpers. Every language test goes through ``run_all``, so each one is
also a differential test: all eight engine configurations must agree."""

from __future__ import annotations

import pytest

from emberlang.difftest import Outcome, check
from emberlang.errors import CompileError
from emberlang.runner import compile_source


def run_all(source: str, max_steps: int | None = 500_000) -> Outcome:
    reference, mismatches = check(source, max_steps)
    assert not mismatches, mismatches[0].describe()
    return reference


def out(source: str) -> list[str]:
    """Lines printed by a program that must run cleanly on every configuration."""
    result = run_all(source)
    assert result.status == "ok", result.detail
    return result.output.splitlines()


def fails(source: str) -> str:
    """'message at line:col' of the runtime error every configuration must raise."""
    result = run_all(source)
    assert result.status == "runtime-error", (result.status, result.output)
    return result.detail


def compile_errors(source: str) -> list[str]:
    with pytest.raises(CompileError) as info:
        compile_source(source)
    return [f"{d.message} at {d.line}:{d.col}" for d in info.value.diagnostics]
