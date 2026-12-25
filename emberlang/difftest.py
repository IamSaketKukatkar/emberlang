"""Differential testing: run one program every way we can and compare.

The reference is the tree-walking interpreter. Against it we run the VM with
every optimisation off, with each optimisation on by itself, with all of them
on, and with the garbage collector in stress mode. Every run must print
exactly the same text and finish in exactly the same way (cleanly, with the
same error at the same line and column, or by hitting the step limit).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .errors import (
    CompileError,
    EmberRuntimeError,
    InternalError,
    StepLimitExceeded,
)
from .generator import generate
from .runner import Options, run_source

#: (name, options). The first entry is the reference everything is compared to.
CONFIGS: tuple[tuple[str, Options], ...] = (
    ("tree-walker", Options(engine="tree")),
    ("vm: no optimisation", Options(fold=False, peephole=False, superinstructions=False)),
    ("vm: folding only", Options(peephole=False, superinstructions=False)),
    ("vm: peephole only", Options(fold=False, superinstructions=False)),
    ("vm: superinstructions only", Options(fold=False, peephole=False)),
    ("vm: all optimisations", Options()),
    ("vm: all + GC stress", Options(gc_stress=True)),
    (
        "vm: none + GC stress",
        Options(fold=False, peephole=False, superinstructions=False, gc_stress=True),
    ),
)

#: Budget of loop turns plus calls for one fuzz program.
DEFAULT_MAX_STEPS = 20_000


@dataclass(frozen=True)
class Outcome:
    """Everything observable about one run."""

    status: str  # ok, runtime-error, compile-error, step-limit, internal-error
    output: str
    detail: str = ""

    def brief(self) -> str:
        text = self.status if not self.detail else f"{self.status}: {self.detail}"
        return f"{text} (after {self.output.count(chr(10))} lines of output)"


def run_once(source: str, options: Options, max_steps: int | None = DEFAULT_MAX_STEPS) -> Outcome:
    """Run ``source`` under one configuration and capture what happened."""
    chunks: list[str] = []
    options = Options(
        options.engine,
        options.fold,
        options.peephole,
        options.superinstructions,
        options.gc_stress,
        max_steps,
    )
    try:
        run_source(source, options, chunks.append)
    except CompileError as err:
        first = err.diagnostics[0]
        return Outcome("compile-error", "", f"{first.message} at {first.line}:{first.col}")
    except EmberRuntimeError as err:
        return Outcome("runtime-error", "".join(chunks), f"{err.message} at {err.line}:{err.col}")
    except StepLimitExceeded:
        return Outcome("step-limit", "".join(chunks))
    except InternalError as err:
        return Outcome("internal-error", "".join(chunks), str(err))
    except Exception as err:  # noqa: BLE001 - any crash is a finding, not a test failure
        return Outcome("internal-error", "".join(chunks), f"{type(err).__name__}: {err}")
    return Outcome("ok", "".join(chunks))


@dataclass
class Mismatch:
    config: str
    expected: Outcome
    actual: Outcome

    def describe(self) -> str:
        lines = [f"  configuration: {self.config}"]
        if self.expected.output != self.actual.output:
            want = self.expected.output.split("\n")
            got = self.actual.output.split("\n")
            row = next(
                (i for i, (a, b) in enumerate(zip(want, got, strict=False)) if a != b),
                min(len(want), len(got)),
            )
            lines.append(f"  first different output line: {row + 1}")
            lines.append(f"    reference: {want[row][:100] if row < len(want) else '<nothing>'}")
            lines.append(f"    this run:  {got[row][:100] if row < len(got) else '<nothing>'}")
        lines.append(f"  reference ended: {self.expected.brief()}")
        lines.append(f"  this run ended:  {self.actual.brief()}")
        return "\n".join(lines)


def check(source: str, max_steps: int | None = DEFAULT_MAX_STEPS) -> tuple[Outcome, list[Mismatch]]:
    """Run ``source`` under every configuration. Returns (reference outcome, mismatches)."""
    reference = run_once(source, CONFIGS[0][1], max_steps)
    mismatches = []
    for name, options in CONFIGS[1:]:
        outcome = run_once(source, options, max_steps)
        if outcome != reference:
            mismatches.append(Mismatch(name, reference, outcome))
    return reference, mismatches


@dataclass
class FuzzReport:
    programs: int = 0
    runs: int = 0
    statuses: dict[str, int] = field(default_factory=dict)
    output_lines: int = 0
    failures: list[tuple[int, str, list[Mismatch]]] = field(default_factory=list)

    @property
    def first_failing_seed(self) -> int | None:
        return self.failures[0][0] if self.failures else None

    def to_json(self) -> dict:
        return {
            "programs": self.programs,
            "runs": self.runs,
            "configurations": [name for name, _ in CONFIGS],
            "reference_outcomes": dict(sorted(self.statuses.items())),
            "output_lines_compared": self.output_lines,
            "mismatching_programs": len(self.failures),
            "failing_seeds": [seed for seed, _, _ in self.failures],
        }


def fuzz(
    first_seed: int,
    count: int,
    size: int = 40,
    max_steps: int = DEFAULT_MAX_STEPS,
    stop_at_first: bool = False,
) -> FuzzReport:
    """Generate ``count`` programs (seeds first_seed, first_seed+1, ...) and check each."""
    report = FuzzReport()
    for seed in range(first_seed, first_seed + count):
        source = generate(seed, size)
        reference, mismatches = check(source, max_steps)
        report.programs += 1
        report.runs += len(CONFIGS)
        report.statuses[reference.status] = report.statuses.get(reference.status, 0) + 1
        report.output_lines += reference.output.count("\n")
        if mismatches:
            report.failures.append((seed, source, mismatches))
            if stop_at_first:
                break
    return report
