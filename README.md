# emberlang

![CI](https://github.com/IamSaketKukatkar/emberlang/actions/workflows/ci.yml/badge.svg)

**A small programming language, built twice: a simple interpreter that is easy
to trust and a bytecode virtual machine that is fast, with a fuzzer that
proves they behave the same.**

Ember has functions, closures, classes with inheritance, lists, and a
garbage collector written by hand. Everything is plain Python 3.11+ with no
dependencies.

## The result in one paragraph

On 25 December 2026 the fuzzer wrote **30,000 random programs** and ran each
one eight ways: on the reference interpreter, and on the VM with every
optimisation off, each one alone, all of them on, and with the garbage
collector forced to run before every single allocation. That is **240,000
runs and 731,266 lines of output compared: 0 differences.** To check that
"0 differences" means something, I planted **10 deliberate bugs** in the
compiler, the optimiser and the collector, one at a time. The same fuzzer
caught **all 10, each within its first 56 programs.** And 80,000 inputs of
garbage (random bytes, shuffled code, 5,000 open brackets) never once got a
Python traceback out of the front end.

The VM is **1.6x to 3.4x faster** than the reference interpreter and **22x to
39x slower than CPython** running the same algorithms. The second number is
not flattering. It is explained below.

## Why this exists

Most hobby languages stop at "it runs my three example programs". The hard
part of a compiler is not making it work; it is knowing that an optimisation
did not quietly change what some program means. A wrong compiler does not
crash. It prints 41 where it should print 42.

So this project is built around one question: *how would I know if it were
wrong?* The answer is to have two implementations that share as little as
possible, and to compare them on programs no person would think to write.

## Quick start

```
git clone https://github.com/IamSaketKukatkar/emberlang
cd emberlang
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

.venv/bin/ember run examples/tour.ember      # run a program
.venv/bin/ember repl                         # interactive prompt
.venv/bin/ember dis examples/tour.ember      # show the bytecode
.venv/bin/ember fuzz --programs 2000         # compare the engines on random programs
.venv/bin/ember fuzz --plant gc-skip-fields  # plant a bug and watch it get caught
.venv/bin/ember bench                        # the benchmark table below
```

On Windows use `.venv\Scripts\ember`.

A taste of the language (the full reference is in
[docs/LANGUAGE.md](docs/LANGUAGE.md)):

```
fn make_counter() {
  let count = 0;
  return fn() {
    count = count + 1;
    return count;
  };
}

class Shape {
  init(name) { this.name = name; }
  describe() { return this.name + " with area " + str(this.area()); }
}

class Circle < Shape {
  init(radius) { super.init("circle"); this.radius = radius; }
  area() { return 3.14159 * this.radius * this.radius; }
}

print Circle(2).describe();        // circle with area 12.56636
for i in 0..3 { print i * i; }     // 0, 1, 4
```

## A real run

Everything in this section was produced on **25 December 2026** by
`scripts/reproduce.sh`. The raw output is in [docs/results/](docs/results/).

Machine: Apple M5 (10 cores, 16 GB), macOS 26.6, CPython 3.12.16, on mains
power, low power mode off. **The machine was not idle.** Other jobs were
running the whole time: the load average was 21 when the script started,
went above 100 during the first fuzz run, and was between 5 and 7 during the
benchmarks. Fuzz results do not depend on load. Benchmark times do, so they
are CPU time, best of 5, and the table was produced twice to see whether it
moved.

### 1. Differential fuzzing

```
$ ember fuzz --seed 0 --programs 30000
programs generated:        30000 (seeds 0..29999)
configurations per program: 8
total runs compared:       240000
output lines compared:     731266
how the programs ended:    ok 25653, runtime-error 4340, step-limit 7
programs with a mismatch:  0
time:                      1001.9 s
```

A "mismatch" is any difference in the printed output, in whether the program
finished, or in the text, line and column of its runtime error. The 4,340
programs that ended in a runtime error are deliberate: the generator adds
risky statements so that error paths are compared too.

A second run with much larger programs and a tight step limit (so many are
cut off mid-flight) also agreed: 3,000 programs, 24,000 runs, 271,532 lines,
0 mismatches.

### 2. Planted bugs

A fuzzer that finds nothing may just be a weak fuzzer. `emberlang/faults.py`
holds ten one-line bugs of the kind real compilers and collectors have had.
Each was switched on alone and the fuzzer run from seed 0 until it failed:

| planted bug | what it breaks | programs until caught |
|---|---|---|
| `fold-sub-swap` | constant folder computes `b - a` for `a - b` | 4 |
| `fold-int-div` | constant folder uses whole-number division | 30 |
| `peephole-not-jump` | drops a `!` before a jump without flipping the jump | 12 |
| `super-le-as-lt` | fuses `<=` into the `<` compare-and-jump | 1 |
| `loop-no-close` | forgets to close a captured loop variable each turn | 6 |
| `break-no-pop` | `break` leaves the loop body's locals on the stack | 1 |
| `gc-skip-upvalues` | collector ignores what a closure captured | 6 |
| `gc-skip-fields` | collector ignores an object's fields | 56 |
| `gc-skip-globals` | collector does not treat globals as roots | 1 |
| `gc-list-early-pop` | list elements leave the stack before the list is allocated | 4 |

All ten caught. On failure the tool shrinks the program and prints it:

```
$ ember fuzz --plant peephole-not-jump
MISMATCH at seed 11 (3 configurations disagree); first:
  configuration: vm: peephole only
  first different output line: 4
    reference: [1, -9007199254740993, 0]
    this run:  65536
```

The four collector bugs are only visible because of stress mode and because
freed objects are emptied. Without those, a use-after-free in a VM hosted on
Python would silently keep working.

### 3. Garbage in, clean errors out

```
$ ember crashfuzz --inputs 20000
mode       inputs  rejected  compiled  crashes  mismatches
bytes       20000     19899       101        0           0
tokens      20000     19948        52        0           0
mutate      20000     18887      1113        0           0
deep        20000     12314      7686        0           0
```

"rejected" means a normal error message with a line and column. "crashes"
means any other exception. Inputs that happened to compile were run on both
engines and compared.

### 4. Speed

Five programs, each written in Ember and again in Python with the same
algorithm: recursive `fib(27)`, binary trees of depth 11, an n-body
simulation for 8,000 steps, spectral norm for n = 80, and a string-building
loop of 60,000 turns. All seven runs of a benchmark must print the same
answer or no time is reported.

CPU seconds, best of 5:

| benchmark | tree-walker | VM, no opts | VM, all opts | CPython |
|---|---|---|---|---|
| fib | 2.438 | 0.941 | 0.700 | 0.026 |
| binary_trees | 2.408 | 1.806 | 1.334 | 0.058 |
| nbody | 1.857 | 1.587 | 1.160 | 0.030 |
| spectral_norm | 1.773 | 1.300 | 1.028 | 0.036 |
| strings | 2.059 | 1.585 | 1.017 | 0.035 |

| benchmark | VM vs tree-walker | all opts vs none | slower than CPython |
|---|---|---|---|
| fib | 3.48x | 1.34x | 27.1x |
| binary_trees | 1.81x | 1.35x | 23.0x |
| nbody | 1.60x | 1.37x | 38.9x |
| spectral_norm | 1.72x | 1.26x | 28.7x |
| strings | 2.02x | 1.56x | 29.3x |

The second run, minutes later, gave 3.37x / 1.90x / 1.60x / 1.89x / 1.97x
against the tree-walker and 30.5x / 22.2x / 38.5x / 29.6x / 28.4x against
CPython. So read these as "about 2x, and about 30x", not to three digits.

**What each optimisation is worth.** Time is noisy, so the tool also counts
instructions executed, which is exact and the same on every run:

| benchmark | no opts | folding | peephole | superinstructions | saved |
|---|---|---|---|---|---|
| fib | 6,991,834 | 6,991,834 | 6,991,834 | 5,084,972 | 27.3% |
| binary_trees | 9,543,294 | 9,543,294 | 9,543,294 | 6,535,089 | 31.5% |
| nbody | 12,674,236 | 12,674,226 | 12,674,236 | 7,705,369 | 39.2% |
| spectral_norm | 10,846,511 | 10,846,511 | 10,846,511 | 6,956,979 | 35.9% |
| strings | 12,061,443 | 12,061,443 | 12,061,443 | 6,833,721 | 43.3% |

Honest reading: **on these benchmarks, constant folding and the peephole pass
do nothing.** Folding saves 10 instructions out of 12.7 million in nbody and
zero elsewhere. The programs are hand-written and contain no `2 * 3` and no
silly jumps. Superinstructions do all the work: 27% to 43% fewer
instructions, 1.27x to 1.51x faster.

The two small passes do earn their keep on messier code. Over the 1,679
fuzzer programs (of 2,000) that run to the end, folding removes 9.4% of
executed instructions, peephole 1.6%, superinstructions 25.1%, all three
together 35.4% (`scripts/optimisation_effect.py`). That is machine-written
code full of constant expressions, so it flatters folding; real programs sit
somewhere between.

**Why the VM is only about 2x faster than walking the tree.** In C, a
bytecode loop beats a tree-walker by a wide margin because dispatch becomes a
jump through a table. Python has no such jump. Finding the code for an
opcode costs a chain of integer comparisons, and every stack push and pop is
a list operation that is itself interpreted. The tree-walker pays one
dictionary lookup and one method call per node. The VM still wins, mostly on
calls (fib, 3.4x), because it does not create a new environment dictionary
and raise a Python exception for every `return`.

**Why it is about 30x slower than CPython.** Each Ember instruction is
carried out by many CPython instructions: fetch the opcode, compare it a few
times, index the stack, check the operand types, store the result, advance.
(I have not counted them; 30x is the measured total.) CPython does all of that for its own bytecode in compiled C.
An interpreter running on an interpreter pays the bill twice. CPython 3.12
also specialises hot instructions for the types it sees ([PEP 659]); Ember
does nothing of the kind. Getting closer would mean leaving Python: a VM in
C or Rust, or translating Ember functions into Python source.

## How it works

1. **Lexer** (`lexer.py`). Turns text into tokens with a line and column.
   Collects up to 20 errors instead of stopping at the first.
2. **Parser** (`parser.py`). Recursive descent for statements, Pratt parsing
   for expressions: each operator has a binding strength, and one loop
   decides whether the next operator belongs to the expression being built.
   Nesting deeper than 100 is an error message, not a stack overflow.
3. **Resolver** (`resolver.py`). Walks the tree once, links every name to the
   declaration it refers to, and marks variables that an inner function
   captures. Undefined names, `return` outside a function, `this` outside a
   class and similar mistakes are reported here, before anything runs.
4. **Reference interpreter** (`treewalk.py`). Runs the tree directly: one
   short method per kind of node, variables in a chain of dictionaries. Slow
   and obvious on purpose.
5. **Compiler** (`fold.py`, `compiler.py`). Folds constant expressions, then
   turns the tree into instructions for a stack machine. Local variables are
   stack slots; captured variables go through "upvalue" objects so they can
   outlive the function that declared them.
6. **Optimiser** (`optimizer.py`). A peephole pass cleans up jumps and dead
   code. A second pass fuses common sequences into single
   "superinstructions", for example `i = i + 1` from five instructions into
   one.
7. **Virtual machine** (`vm.py`). One loop: fetch an opcode, do it. Calls
   push a frame on the VM's own stack, so Ember recursion never uses Python
   recursion.
8. **Garbage collector** (`heap.py`). Mark-and-sweep. Marks everything
   reachable from the stack, the call frames, open upvalues and globals, then
   empties and drops the rest. Stress mode runs it before every allocation.
9. **Fuzzers** (`generator.py`, `difftest.py`, `crashfuzz.py`,
   `reducer.py`). Described above.

[docs/WALKTHROUGH.md](docs/WALKTHROUGH.md) goes through every file and ends
with five interview questions and honest answers.

An error looks like this (`examples/mistake.ember`):

```
runtime error: division by zero
  --> examples/mistake.ember:5:16
   |
 5 |   return total / len(values);
   |                ^
  called from <script> (line 9)
```

And the disassembler shows what the optimiser did. `for i in 0..10 { total =
total + i * 2; }` compiles to this loop:

```
0009    |  JUMP_IF_NOT_LT_LOCALS 31   1    2  ; -> 0031 [super]
0013    |  GET_LOCAL             1
0015    3  GET_GLOBAL            8            ; total
0017    |  GET_LOCAL_CONST       3    2       ; 2 [super]
0020    |  MUL
0021    |  ADD
0022    |  SET_GLOBAL            8            ; total
0024    |  POPN                  2            ; [super]
0026    2  INC_LOCAL             1    3       ; 1 [super]
0029    |  LOOP                  9            ; -> 0009
```

The whole program executes 205 instructions with superinstructions off and
111 with them on (`ember profile`).

## Design decisions and trade-offs

* **Two engines, one front end.** The lexer, parser and resolver are shared.
  That keeps the comparison about the hard part (compiler, optimiser, VM,
  collector) but means a parser bug is invisible to the fuzzer. Ordinary
  tests cover the front end.
* **Errors are part of the contract.** Both engines must report the same
  message at the same line and column. This forced a precise evaluation
  order: operands left to right, both evaluated before any type check, and
  in `a.m(x)` the method is looked up *after* the arguments. That last rule
  exists so that fusing "get method" and "call" into one instruction cannot
  change behaviour.
* **A fresh loop variable per turn.** Closures made inside a `for` each see
  their own `i`. It costs one extra push per turn and is the source of the
  `loop-no-close` planted bug.
* **A real collector on top of Python.** The VM's objects are Python
  objects, so Python would free them anyway. The collector still decides
  when an object is dead and then empties it, which turns "the collector
  missed a root" into a loud failure. The alternative, a byte array with
  hand-rolled layouts, would be more realistic and several times slower
  again.
* **Opcode numbers are chosen by measurement.** Dispatch is a tree of
  comparisons, so the most frequent opcodes get the lowest numbers and the
  shortest path. The order comes from a profile of the *optimised*
  benchmarks, which is why the unoptimised VM is slightly handicapped in the
  table above.
* **Counting instructions without paying for it.** `ember profile` runs a
  copy of the VM loop with a counter added, generated from the loop's own
  source at run time. The normal loop has no counter.
* **Steps, not seconds.** Fuzzed programs are stopped by a step budget that
  both engines count identically (loop turns and calls), so a program cut
  off early is still comparable.

## Exit codes

| code | meaning |
|---|---|
| 0 | success |
| 1 | the program had a compile or runtime error; or a fuzz run found a mismatch or a crash |
| 2 | wrong usage: unknown option, bad number, file missing, unreadable, not UTF-8 or too large |
| 3 | internal error: a bug in emberlang itself (the VM tripped one of its own checks) |
| 130 | interrupted with Ctrl-C |

Errors go to standard error. Program output goes to standard output.
`fuzz`, `crashfuzz`, `bench` and `profile` accept `--json`.

## Honest limitations

* **This is not a proof.** 240,000 agreeing runs say the engines agree on
  what the generator can express. The generator writes well-typed programs
  from a fixed set of shapes, with short loops and small data so that every
  program finishes quickly. Long-running loops, big lists and long strings
  are covered only by hand-written tests. Csmith, the tool this idea
  comes from, spent years growing its generator and found more than 325 bugs
  in production C compilers ([Yang et al.]); mine is a few hundred lines.
* **Shared code hides shared bugs.** A mistake in the parser, the resolver,
  or my understanding of Python's arithmetic is the same mistake in both
  engines. One planted bug (`gc-skip-fields`) was caught by only one of the
  seven VM configurations, which shows how thin the margin can be.
* **The collector manages lifetimes, not bytes.** It counts objects, not
  memory. Strings are plain values and are never collected by it. It is not
  incremental or generational; every collection stops the program and visits
  every live object.
* **Slow.** About 30x slower than CPython, which is itself not fast. Fine
  for a teaching language, useless for real work.
* **Benchmarks were run on a busy machine,** in one process each, with CPU
  time as the clock. The ratios were stable across two runs, but I have no
  measurement from an idle machine to compare the absolute times with.
* **Small language.** No modules, no maps, no string indexing, no exceptions
  to catch, no float literals with exponents, no `+=`. Property names are
  looked up in a dictionary on every access; there are no inline caches or
  hidden classes.
* **Error display.** The caret is placed by character count, so it sits in
  the wrong column after wide characters such as emoji or tabs. The VM
  prints a call chain on a runtime error; the tree-walker does not.
* **The `tokens` crash-fuzz mode is weak.** Only 52 of its 20,000 inputs got
  past the compiler, so it mostly exercises error recovery.
* **Tested on macOS only by me.** The CI file runs Linux, macOS and Windows
  on Python 3.11 to 3.13, and I ran the tests locally on 3.11, 3.12 and 3.13,
  but the Windows jobs have never run because this repository has not been
  pushed anywhere yet.

## Sources

Pages I read while building this, and what I took from each.

* Robert Nystrom, *Crafting Interpreters*:
  [Closures](https://craftinginterpreters.com/closures.html) (open and closed
  upvalues),
  [Garbage Collection](https://craftinginterpreters.com/garbage-collection.html)
  (mark-sweep, the roots, a stress flag, growing the threshold by a factor of
  two) and
  [Methods and Initializers](https://craftinginterpreters.com/methods-and-initializers.html)
  (fusing method lookup and call). The VM's overall shape follows this book.
  The language, the code and the tests here are my own; Ember is not Lox and
  does not use the book's test suite.
* Bob Nystrom,
  [Pratt Parsers: Expression Parsing Made Easy](https://journal.stuffwithstuff.com/2011/03/19/pratt-parsers-expression-parsing-made-easy/).
* Xuejun Yang, Yang Chen, Eric Eide, John Regehr,
  [Finding and Understanding Bugs in C Compilers](https://users.cs.utah.edu/~regehr/papers/pldi11-preprint.pdf)
  (PLDI 2011). Random valid programs plus comparing several compilers. I read
  the abstract and introduction only.
* M. Anton Ertl, David Gregg,
  [The Structure and Performance of Efficient Interpreters](https://www.jilp.org/vol5/v5paper12.pdf)
  (2003), on why dispatch dominates interpreter cost. I read the abstract and
  introduction only.
* Roberto Ierusalimschy, Luiz Henrique de Figueiredo, Waldemar Celes,
  [The Implementation of Lua 5.0](https://www.lua.org/doc/jucs05.pdf). The
  case for a register machine, which Ember does not have. I read the abstract
  and introduction only.
* Mark Shannon, [PEP 659: Specializing Adaptive Interpreter][PEP 659].
* The Computer Language Benchmarks Game descriptions of
  [n-body](https://benchmarksgame-team.pages.debian.net/benchmarksgame/description/nbody.html),
  [spectral-norm](https://benchmarksgame-team.pages.debian.net/benchmarksgame/description/spectralnorm.html)
  and
  [binary-trees](https://benchmarksgame-team.pages.debian.net/benchmarksgame/description/binarytrees.html).
  My versions are smaller and simpler. The tests check two of them against
  the reference output files linked from those pages: the starting energy
  -0.169075164 for n-body, and 1.274219991 for spectral norm at n = 100.
* Python documentation,
  [Integer string conversion length limitation](https://docs.python.org/3/library/stdtypes.html#integer-string-conversion-length-limitation),
  the reason very large integers cannot be printed.

[PEP 659]: https://peps.python.org/pep-0659/
[Yang et al.]: https://users.cs.utah.edu/~regehr/papers/pldi11-preprint.pdf

## Project layout

```
emberlang/
  lexer.py  parser.py  syntax.py  resolver.py     front end
  errors.py                                       error types, messages, caret display
  semantics.py  treewalk.py                       reference interpreter
  fold.py  compiler.py  optimizer.py  bytecode.py compiler and optimiser
  opcodes.py  objects.py  heap.py  vm.py          virtual machine and collector
  disasm.py  profile.py                           bytecode listing, instruction counts
  generator.py  difftest.py  faults.py            random programs, comparison, planted bugs
  crashfuzz.py  reducer.py                        bad-input fuzzing, program shrinking
  bench.py  benchmarks/                           benchmark runner, programs, Python twins
  runner.py  repl.py  cli.py                      session, prompt, command line
tests/            396 tests
examples/         four small programs
scripts/          reproduce.sh (every number above), optimisation_effect.py
docs/             LANGUAGE.md, WALKTHROUGH.md, results/ (raw output of the runs)
```

## Running the tests

```
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/pytest -q
.venv/bin/pip-audit
.venv/bin/bandit -r emberlang -ll
```

The 396 tests take well under a minute. They include a small differential fuzz
run, every planted bug, and a check that the generator reaches every opcode.

## License

MIT. See [LICENSE](LICENSE).
