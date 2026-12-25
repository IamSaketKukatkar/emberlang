"""The generator, the differential fuzzer, the crash fuzzer and the reducer."""

import sys

import pytest

from emberlang import crashfuzz, difftest, faults, opcodes
from emberlang.errors import CompileError
from emberlang.generator import generate
from emberlang.profile import count_instructions
from emberlang.reducer import reduce_source
from emberlang.runner import Options, compile_source

SEEDS = range(150)


def test_generation_is_deterministic():
    assert generate(7) == generate(7)
    assert generate(7) != generate(8)
    assert generate(3, size=10) != generate(3, size=80)


def test_every_generated_program_compiles():
    for seed in SEEDS:
        compile_source(generate(seed))


def test_most_generated_programs_run_to_the_end_and_print_something():
    outcomes = [difftest.run_once(generate(seed), difftest.CONFIGS[0][1]) for seed in SEEDS]
    finished = [o for o in outcomes if o.status == "ok"]
    assert len(finished) >= 0.7 * len(outcomes)
    assert sum(o.output.count("\n") for o in outcomes) >= 10 * len(outcomes)
    assert any(o.status == "runtime-error" for o in outcomes)  # errors are compared too


def test_generated_programs_use_every_instruction_the_vm_has():
    plain = Options(fold=False, peephole=False, superinstructions=False)
    seen: set[str] = set()
    for seed in range(300):
        for options in (Options(), plain):
            try:
                seen |= set(count_instructions(generate(seed), options))
            except Exception:  # noqa: BLE001, S110 - programs that fail still count up to there
                pass
    assert set(opcodes.NAMES) - seen == set()


def test_all_configurations_agree_on_random_programs():
    report = difftest.fuzz(0, 60)
    assert report.programs == 60 and report.runs == 60 * len(difftest.CONFIGS)
    assert report.failures == []
    assert report.to_json()["mismatching_programs"] == 0


def test_all_configurations_agree_on_bigger_programs_with_a_tight_step_limit():
    assert difftest.fuzz(1000, 15, size=120, max_steps=300).failures == []


@pytest.mark.parametrize("name", sorted(faults.FAULTS))
def test_the_fuzzer_catches_every_planted_bug(name):
    with faults.planted(name):
        report = difftest.fuzz(0, 400, stop_at_first=True)
    assert report.failures, f"{name} was not caught in 400 programs"
    # And the same program is fine once the bug is switched off again.
    _, source, _ = report.failures[0]
    assert difftest.check(source)[1] == []


def test_compiler_bugs_show_up_without_gc_stress_and_gc_bugs_need_it():
    with faults.planted("fold-sub-swap"):
        report = difftest.fuzz(0, 100, stop_at_first=True)
    assert {m.config for m in report.failures[0][2]} >= {
        "vm: folding only",
        "vm: all optimisations",
    }
    with faults.planted("gc-list-early-pop"):
        report = difftest.fuzz(0, 100, stop_at_first=True)
    assert {m.config for m in report.failures[0][2]} <= {
        "vm: all + GC stress",
        "vm: none + GC stress",
    }


def test_a_mismatch_is_described_usefully():
    with faults.planted("fold-sub-swap"):
        _, mismatches = difftest.check("print 10 - 3;\nprint 1;")
    text = mismatches[0].describe()
    assert "vm: folding only" in text and "first different output line: 1" in text
    assert "reference: 7" in text and "this run:  -7" in text


def test_reducer_shrinks_a_failing_program():
    with faults.planted("loop-no-close"):
        report = difftest.fuzz(0, 100, stop_at_first=True)
        _, source, _ = report.failures[0]
        small = reduce_source(source, lambda text: bool(difftest.check(text)[1]))
        assert difftest.check(small)[1]
    assert len(small.splitlines()) <= 12 < len(source.splitlines())
    assert difftest.check(small)[1] == []


def test_reducer_removes_blocks_and_keeps_what_matters():
    source = (
        "let a = 1;\nif a {\n  print 1;\n  print 2;\n}\nwhile false {\n  print 3;\n}\nprint 99;\n"
    )
    assert reduce_source(source, lambda text: "print 99;" in text) == "print 99;\n"
    # The 'if' wrapper is peeled off and the statement inside it is kept.
    assert reduce_source(source, lambda text: "print 2;" in text) == "  print 2;\n"
    assert reduce_source("print 1;\n", lambda text: True) == "print 1;\n"
    assert reduce_source(source, lambda text: text == source, max_attempts=5) == source


@pytest.mark.parametrize("mode", crashfuzz.MODES)
def test_the_front_end_never_crashes(mode):
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)
    try:
        for seed in range(250):
            try:
                compile_source(crashfuzz.make_input(mode, seed))
            except CompileError as err:
                assert err.diagnostics and all(d.line >= 1 and d.col >= 1 for d in err.diagnostics)
    finally:
        sys.setrecursionlimit(limit)


def test_crash_fuzz_report_counts_add_up_and_engines_agree():
    for mode in crashfuzz.MODES:
        report = crashfuzz.crash_fuzz(mode, 0, 200)
        assert report.inputs == 200 == report.rejected + report.compiled
        assert report.crashes == [] and report.mismatches == []
    assert crashfuzz.crash_fuzz("mutate", 0, 300).compiled > 0
    assert crashfuzz.crash_fuzz("deep", 0, 100).compiled > 0


def test_crash_fuzz_inputs_are_deterministic_and_varied():
    assert crashfuzz.make_input("bytes", 3) == crashfuzz.make_input("bytes", 3)
    assert len({crashfuzz.make_input("tokens", seed) for seed in range(50)}) == 50
    with pytest.raises(ValueError, match="unknown mode"):
        crashfuzz.make_input("nope", 0)


def test_a_crash_would_be_reported(monkeypatch):
    def broken(source):
        raise RuntimeError("boom")

    monkeypatch.setattr(crashfuzz, "compile_source", broken)
    report = crashfuzz.crash_fuzz("tokens", 0, 3)
    assert len(report.crashes) == 3 and "RuntimeError: boom" in report.crashes[0][2]
    assert report.to_json()["front_end_crashes"] == 3
