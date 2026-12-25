"""How many instructions does each optimisation save on random programs?

The benchmark programs are hand-written and contain almost nothing for the
constant folder or the peephole pass to do. Generated programs are full of
constant expressions and awkward jumps, so they show those two passes at work.

Usage:  python scripts/optimisation_effect.py [number of programs]
"""

from __future__ import annotations

import sys

from emberlang.errors import EmberError
from emberlang.generator import generate
from emberlang.profile import count_instructions
from emberlang.runner import Options

STEPS = 20000
CONFIGS = {
    "none": Options(fold=False, peephole=False, superinstructions=False, max_steps=STEPS),
    "fold": Options(fold=True, peephole=False, superinstructions=False, max_steps=STEPS),
    "peephole": Options(fold=False, peephole=True, superinstructions=False, max_steps=STEPS),
    "super": Options(fold=False, peephole=False, superinstructions=True, max_steps=STEPS),
    "all": Options(max_steps=STEPS),
}


def main() -> int:
    wanted = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    totals = dict.fromkeys(CONFIGS, 0)
    used = 0
    for seed in range(wanted):
        source = generate(seed)
        counts = {}
        try:
            for name, options in CONFIGS.items():
                counts[name] = sum(count_instructions(source, options).values())
        except EmberError:
            continue  # only programs that run to the end are counted
        used += 1
        for name, count in counts.items():
            totals[name] += count
    print(f"programs generated: {wanted} (seeds 0..{wanted - 1}); ran to the end: {used}")
    print(f"{'configuration':<14}{'instructions':>14}{'saved':>9}")
    for name, total in totals.items():
        saved = 100.0 * (totals["none"] - total) / totals["none"]
        print(f"{name:<14}{total:>14,}{saved:>8.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
