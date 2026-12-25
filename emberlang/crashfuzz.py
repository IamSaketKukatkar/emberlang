"""Robustness fuzzing: feed the front end garbage and make sure it only ever
answers with a clean compile error.

Three kinds of input, from least to most structured:

* ``bytes``: random bytes, decoded as UTF-8 with bad sequences replaced.
* ``tokens``: random sequences of statement fragments and single tokens.
  These get much further into the parser than random bytes do.
* ``mutate``: a valid generated program with a few characters deleted,
  duplicated, swapped or replaced. These often get past the parser and
  exercise the resolver and compiler.
* ``deep``: one construct repeated hundreds or thousands of times (brackets,
  blocks, operators, property chains). A recursive-descent parser that does
  not limit its depth dies on these with Python's RecursionError.

The front end passes if every input either compiles or raises CompileError.
Any other exception is a crash. Inputs that do compile are also run on the
tree-walker and on the VM (with a small step budget), and the two results are
compared, so this doubles as a differential test on very strange programs.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .difftest import Outcome, run_once
from .errors import CompileError
from .generator import generate
from .lexer import KEYWORDS
from .runner import Options, compile_source

MODES = ("bytes", "tokens", "mutate", "deep")

_VOCABULARY = (
    sorted(KEYWORDS)
    + list("(){}[],.;+-*/%!=<>")
    + ["==", "!=", "<=", ">=", "..", "a", "b", "c", "x", "len", "push", "init"]
    + ["0", "1", "2", "7", "1.5", '"s"', '""', "\n", "// c\n", "/* c */"]
)
_FRAGMENTS = (
    "let a = 1;", "let b = a;", "let c;", "print a;", "print b + 1;", "a = a + 1;", "b = [a, 2];",
    "{", "}", "} else {", "if a {", "if a < 2 {", "while a {", "while a < 3 { a = a + 1;",
    "for i in 0..3 {", "for i in a..b {", "break;", "continue;", "return;", "return a;",
    "fn f(x) {", "fn g() {", "f(1);", "g();", "print f(a);", "let h = fn(y) { return y; };",
    "class A {", "class B < A {", "init(v) { this.v = v; }", "m() {", "m(x) { return this.v; }",
    "super.m();", "print this;", "let o = A();", "let o = A(1);", "o.v = 2;", "print o.m();",
    "print o.m(1);", "b[0] = 3;", "print b[a];", "print len(b);", "push(b, o);", "print a / 0;",
    "print -a;", "print !a;", "print a and b or c;", 'print "s" + a;', "x;", "a.b.c;", "a();",
)  # fmt: skip
_SNIPPETS = [
    "(",
    ")",
    "{",
    "}",
    ";",
    '"',
    "fn",
    "class",
    "this",
    "super",
    "..",
    "=",
    ".",
    "\x00",
    "\r\n",
]
# (opening text, closing text, core) patterns for the "deep" mode.
_DEEP = (
    ("(", ")", "1"),
    ("[", "]", "1"),
    ("-", "", "1"),
    ("!", "", "true"),
    ("{ ", " }", "print 1;"),
    ("if true { ", " }", "print 1;"),
    ("while false { ", " }", "print 1;"),
    ("fn() { return ", "; }", "1"),
    ("fn f() { ", " }", "print 1;"),
    ("1 + ", "", "1"),
    ("", " - 1", "1"),
    ("", ".a", "x"),
    ("", "(1)", "len"),
    ("", "[0]", '"s"'),
    ("x = ", "", "1"),
    ("true and ", "", "false"),
    ("if false { } else ", "", "{ }"),
    ("class A { m() { ", " } }", "print 1;"),
    ("/* ", " */", "x"),
    ('"', '"', "s"),
)
_VM = Options()
_TREE = Options(engine="tree")
_STEP_BUDGET = 2000


def make_input(mode: str, seed: int) -> str:
    """The fuzz input for (mode, seed). Deterministic."""
    r = random.Random(f"{mode}:{seed}")  # noqa: S311 - test data, not security
    if mode == "bytes":
        data = bytes(r.randrange(256) for _ in range(r.randrange(0, 200)))
        return data.decode("utf-8", errors="replace")
    if mode == "tokens":
        # Mostly whole statement pieces, so a fair share gets past the parser.
        pieces = [
            r.choice(_FRAGMENTS) if r.random() < 0.8 else r.choice(_VOCABULARY)
            for _ in range(r.randrange(1, 30))
        ]
        return " ".join(pieces)
    if mode == "mutate":
        text = generate(seed, size=12)
        for _ in range(r.randrange(1, 4)):
            at = r.randrange(len(text))
            span = r.randrange(1, 6)
            action = r.randrange(5)
            if action == 0:
                text = text[:at] + text[at + span :]
            elif action == 1:
                text = text[:at] + text[at : at + span] * 2 + text[at + span :]
            elif action == 2:
                text = text[:at] + r.choice(_SNIPPETS) + text[at:]
            elif action == 3:
                other = r.randrange(len(text))
                low, high = min(at, other), max(at, other)
                text = text[:low] + text[high : high + span] + text[low:high] + text[high + span :]
            else:
                text = text[:at] + r.choice(_VOCABULARY) + text[at + span :]
        return text
    if mode == "deep":
        opening, closing, core = r.choice(_DEEP)
        count = r.choice([1, 5, 40, 90, 110, 500, 3000])
        text = opening * count + core + closing * count
        return (
            text if r.random() < 0.3 else f"let x = nil; print {text};" if "{" not in text else text
        )
    raise ValueError(f"unknown mode {mode!r}")


@dataclass
class CrashReport:
    inputs: int = 0
    rejected: int = 0  # clean compile errors
    compiled: int = 0
    ran_ok: int = 0
    crashes: list[tuple[str, int, str]] = field(default_factory=list)
    mismatches: list[tuple[str, int, Outcome, Outcome]] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "inputs": self.inputs,
            "rejected_with_a_clean_error": self.rejected,
            "compiled": self.compiled,
            "compiled_and_ran_to_the_end": self.ran_ok,
            "front_end_crashes": len(self.crashes),
            "engine_mismatches": len(self.mismatches),
        }


def check_input(mode: str, seed: int, report: CrashReport) -> None:
    source = make_input(mode, seed)
    report.inputs += 1
    try:
        compile_source(source)
    except CompileError:
        report.rejected += 1
        return
    except Exception as err:  # noqa: BLE001 - this is exactly what we are hunting for
        report.crashes.append((mode, seed, f"{type(err).__name__}: {err}"))
        return
    report.compiled += 1
    reference = run_once(source, _TREE, _STEP_BUDGET)
    actual = run_once(source, _VM, _STEP_BUDGET)
    if reference.status == "ok":
        report.ran_ok += 1
    if reference != actual:
        report.mismatches.append((mode, seed, reference, actual))


def crash_fuzz(mode: str, first_seed: int, count: int) -> CrashReport:
    report = CrashReport()
    for seed in range(first_seed, first_seed + count):
        check_input(mode, seed, report)
    return report
