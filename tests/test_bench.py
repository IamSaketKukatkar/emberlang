"""The benchmark programs and their Python twins."""

import pytest

from emberlang import bench
from emberlang.benchmarks.twins import BENCHMARKS
from emberlang.difftest import check

SMALL = {"fib": 12, "binary_trees": 4, "nbody": 20, "spectral_norm": 6, "strings": 120}


@pytest.mark.parametrize("name", sorted(BENCHMARKS))
def test_every_engine_configuration_and_the_python_twin_print_the_same(name):
    twin, _, _ = BENCHMARKS[name]
    source = bench.load_program(name, SMALL[name])
    reference, mismatches = check(source, max_steps=None)
    assert mismatches == []
    assert reference.status == "ok"
    assert reference.output.splitlines() == twin(SMALL[name])


def test_known_answers():
    assert BENCHMARKS["fib"][0](20) == ["6765"]
    assert BENCHMARKS["binary_trees"][0](4)[0] == "stretch tree of depth 5 has 63 nodes"
    # The published answers for these two: 1.274219991 (n = 100) and -0.169075164.
    assert BENCHMARKS["spectral_norm"][0](100)[0].startswith("1.274219991")
    assert BENCHMARKS["nbody"][0](0) == ["-0.16907516382852447", "-0.16907516382852447"]
    # By hand: of 0, 7919, 15838, ... only "0" reads the same backwards;
    # lengths are 3 + 9 + ten times 11.
    assert BENCHMARKS["strings"][0](12) == ["1", "122", "87109|90178"]


def test_run_benchmark_reports_every_configuration():
    result = bench.run_benchmark("fib", repeat=1, scale=0.4)
    assert result.size == 11
    assert set(result.seconds) == {key for key, _, _ in bench.CONFIGS} | {"python"}
    assert all(value >= 0 for value in result.seconds.values())
    counts = result.instructions
    assert counts["vm_none"] == counts["vm_fold"] == counts["vm_peephole"] > counts["vm_super"]
    assert counts["vm_super"] == counts["vm_all"]
    data = result.to_json()
    assert data["name"] == "fib" and "times_slower_than_cpython" in data
    table = bench.format_table([result])
    assert "fib" in table and "Instructions executed" in table


def test_a_wrong_answer_stops_the_benchmark(monkeypatch):
    twin, size, text = BENCHMARKS["fib"]
    monkeypatch.setitem(BENCHMARKS, "fib", (lambda n: ["wrong"], size, text))
    with pytest.raises(AssertionError, match="differs from the Python version"):
        bench.run_benchmark("fib", repeat=1, scale=0.3)
