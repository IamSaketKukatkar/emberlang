"""Benchmark runner.

For each benchmark program it measures: the tree-walking interpreter, the VM
with no optimisations, the VM with each optimisation on by itself, the VM
with all of them, and the same algorithm written directly in Python.

Before any timing is reported, the output of every run is compared: all the
Ember runs must print the same thing, and so must the Python version. Times
are CPU seconds (not wall-clock), best of several repeats, with the
configurations interleaved so a burst of background load hits all of them.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from importlib import resources

from .benchmarks.twins import BENCHMARKS
from .profile import count_instructions
from .runner import Options, run_source

_OFF = {"fold": False, "peephole": False, "superinstructions": False}

#: (key, label, options)
CONFIGS: tuple[tuple[str, str, Options], ...] = (
    ("tree", "tree-walker", Options(engine="tree")),
    ("vm_none", "VM, no optimisations", Options(**_OFF)),
    ("vm_fold", "VM + constant folding", Options(**{**_OFF, "fold": True})),
    ("vm_peephole", "VM + peephole", Options(**{**_OFF, "peephole": True})),
    ("vm_super", "VM + superinstructions", Options(**{**_OFF, "superinstructions": True})),
    ("vm_all", "VM, all optimisations", Options()),
)


def load_program(name: str, size: int) -> str:
    """Source of a benchmark with its problem size filled in."""
    text = resources.files("emberlang.benchmarks").joinpath(f"{name}.ember").read_text("utf-8")
    return text.replace("SIZE", str(size))


@dataclass
class BenchResult:
    name: str
    size: int
    description: str
    seconds: dict[str, float] = field(default_factory=dict)  # config key or "python" -> best
    instructions: dict[str, int] = field(default_factory=dict)  # VM config key -> count
    output_lines: int = 0

    def ratio(self, top: str, bottom: str) -> float:
        return self.seconds[top] / self.seconds[bottom] if self.seconds[bottom] > 0 else 0.0

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "size": self.size,
            "cpu_seconds": {key: round(value, 4) for key, value in self.seconds.items()},
            "instructions_executed": self.instructions,
            "vm_speedup_over_tree_walker": round(self.ratio("tree", "vm_all"), 2),
            "all_optimisations_speedup": round(self.ratio("vm_none", "vm_all"), 2),
            "times_slower_than_cpython": round(self.ratio("vm_all", "python"), 1),
        }


def run_benchmark(name: str, repeat: int = 3, scale: float = 1.0) -> BenchResult:
    """Time one benchmark under every configuration. Raises if outputs differ."""
    twin, default_size, description = BENCHMARKS[name]
    size = max(1, round(default_size * scale))
    source = load_program(name, size)
    result = BenchResult(name, size, description)
    expected = [line + "\n" for line in twin(size)]
    result.output_lines = len(expected)

    for _ in range(repeat):
        for key, label, options in CONFIGS:
            lines: list[str] = []
            start = time.process_time()
            run_source(source, options, lines.append)
            elapsed = time.process_time() - start
            if lines != expected:
                raise AssertionError(f"{name}: output of '{label}' differs from the Python version")
            result.seconds[key] = min(elapsed, result.seconds.get(key, elapsed))
        start = time.process_time()
        twin(size)
        elapsed = time.process_time() - start
        result.seconds["python"] = min(elapsed, result.seconds.get("python", elapsed))

    for key, _, options in CONFIGS[1:]:
        result.instructions[key] = sum(count_instructions(source, options).values())
    return result


def format_table(results: list[BenchResult]) -> str:
    """The human-readable report."""
    out = ["CPU seconds, best of the repeats (lower is better)", ""]
    header = f"{'benchmark':<14}" + "".join(f"{label:>10}" for label in _SHORT.values())
    out.append(header)
    for r in results:
        row = f"{r.name:<14}" + "".join(f"{r.seconds[key]:>10.3f}" for key in _SHORT)
        out.append(row)
    out += ["", "What the numbers mean", ""]
    out.append(
        f"{'benchmark':<14}{'VM vs tree':>12}{'fold':>8}{'peephole':>10}{'super':>8}"
        f"{'all opts':>10}{'vs CPython':>13}"
    )
    for r in results:
        out.append(
            f"{r.name:<14}"
            f"{r.ratio('tree', 'vm_all'):>10.2f}x "
            f"{r.ratio('vm_none', 'vm_fold'):>6.2f}x "
            f"{r.ratio('vm_none', 'vm_peephole'):>8.2f}x "
            f"{r.ratio('vm_none', 'vm_super'):>6.2f}x "
            f"{r.ratio('vm_none', 'vm_all'):>8.2f}x "
            f"{r.ratio('vm_all', 'python'):>8.1f}x slower"
        )
    out += [
        "",
        "  VM vs tree: tree-walker time / VM (all optimisations) time",
        "  fold, peephole, super, all opts: unoptimised VM time / time with that optimisation",
        "  vs CPython: VM (all optimisations) time / time of the same algorithm in Python",
        "",
        "Instructions executed by the VM (exact; the same on every run)",
        "",
        f"{'benchmark':<14}{'none':>13}{'fold':>13}{'peephole':>13}{'super':>13}{'all':>13}{'saved':>8}",
    ]
    for r in results:
        counts = r.instructions
        saved = 100.0 * (1 - counts["vm_all"] / counts["vm_none"])
        out.append(
            f"{r.name:<14}{counts['vm_none']:>13,}{counts['vm_fold']:>13,}"
            f"{counts['vm_peephole']:>13,}{counts['vm_super']:>13,}{counts['vm_all']:>13,}"
            f"{saved:>7.1f}%"
        )
    return "\n".join(out)


_SHORT = {
    "tree": "tree",
    "vm_none": "vm-none",
    "vm_fold": "vm-fold",
    "vm_peephole": "vm-peep",
    "vm_super": "vm-super",
    "vm_all": "vm-all",
    "python": "cpython",
}
