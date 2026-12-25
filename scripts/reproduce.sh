#!/usr/bin/env bash
# Re-runs every measurement quoted in the README and saves the raw output in
# docs/results/. Takes roughly 20 minutes on the machine described there.
set -u
cd "$(dirname "$0")/.."
EMBER="${EMBER:-.venv/bin/ember}"
OUT=docs/results
mkdir -p "$OUT"

{
  echo "date: $(date '+%Y-%m-%d %H:%M %Z')"
  echo "python: $($(dirname "$EMBER")/python --version 2>&1)"
  echo "system: $(uname -sm)"
  echo "load before the runs: $(uptime | sed 's/.*load averages*: *//')"
} > "$OUT/machine.txt"

echo "1/6 differential fuzz (30,000 programs)"
"$EMBER" fuzz --seed 0 --programs 30000 > "$OUT/fuzz.txt" 2>&1

echo "2/6 differential fuzz, large programs with a tight step limit"
"$EMBER" fuzz --seed 100000 --programs 3000 --size 150 --max-steps 3000 > "$OUT/fuzz_large_programs.txt" 2>&1

echo "3/6 planted bugs"
: > "$OUT/planted_bugs.txt"
for bug in fold-sub-swap fold-int-div peephole-not-jump super-le-as-lt loop-no-close \
           break-no-pop gc-skip-upvalues gc-skip-fields gc-skip-globals gc-list-early-pop; do
  "$EMBER" fuzz --seed 0 --programs 3000 --plant "$bug" >> "$OUT/planted_bugs.txt" 2>&1
  echo "exit code: $?" >> "$OUT/planted_bugs.txt"
  echo "------------------------------------------------------------" >> "$OUT/planted_bugs.txt"
done

echo "4/6 crash fuzz (4 x 20,000 inputs)"
"$EMBER" crashfuzz --inputs 20000 > "$OUT/crashfuzz.txt" 2>&1

echo "5/6 benchmarks"
"$EMBER" bench --repeat 5 > "$OUT/bench.txt" 2>&1

echo "6/6 examples"
{
  for f in examples/tour.ember examples/closures_in_loops.ember examples/mistake.ember; do
    echo "\$ ember run $f"; "$EMBER" run "$f" 2>&1; echo
  done
  echo "\$ ember run examples/linked_list.ember --gc-stats"
  "$EMBER" run examples/linked_list.ember --gc-stats 2>&1
} > "$OUT/examples.txt"
echo "load after the runs: $(uptime | sed 's/.*load averages*: *//')" >> "$OUT/machine.txt"
echo "done; see $OUT/"
