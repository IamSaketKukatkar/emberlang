"""The VM's internals: the dispatch layout, the heap and the garbage collector."""

import gc

import pytest

from emberlang import faults, opcodes
from emberlang.errors import InternalError
from emberlang.heap import INITIAL_THRESHOLD
from emberlang.objects import ObjInstance, ObjList
from emberlang.profile import count_instructions
from emberlang.runner import Options, Session, run_source


def run(source: str, **options) -> tuple[Session, list[str]]:
    lines: list[str] = []
    session = run_source(source, Options(**options), lines.append)
    return session, "".join(lines).splitlines()


def test_dispatch_tree_matches_the_opcode_numbers():
    # vm.py searches by number with '<' comparisons at these boundaries.
    assert [opcodes.NAMES[n] for n in range(4)] == ["GET_LOCAL", "GET_LOCAL2", "ADD", "GET_GLOBAL"]
    assert [opcodes.NAMES[n] for n in (4, 5, 6, 7)] == ["RETURN", "CALL", "INVOKE", "SUPER_INVOKE"]
    assert [opcodes.NAMES[n] for n in (8, 9, 10, 11)] == [
        "GET_LOCAL_CONST", "SUB_CONST", "SET_LOCAL_POP", "MUL",
    ]  # fmt: skip
    assert [opcodes.NAMES[n] for n in range(12, 28)] == [
        "JUMP_IF_NOT_LT", "POP", "GET_LOCAL_FIELD", "SET_FIELD", "ADD_CONST", "LOOP", "CONST",
        "GET_INDEX", "JUMP_IF_NOT_EQ", "GET_FIELD", "SET_FIELD_POP", "INC_LOCAL",
        "JUMP_IF_NOT_LT_LOCALS", "POP_JUMP_IF_FALSE", "SUB", "SET_LOCAL",
    ]  # fmt: skip
    assert [opcodes.NAMES[n] for n in range(28, 44)] == [
        "NIL", "DIV", "JUMP", "LT", "JUMP_IF_NOT_GE", "JUMP_IF_NOT_GT", "JUMP_IF_NOT_LE",
        "DEC_LOCAL", "GET_UPVALUE", "SET_UPVALUE", "SET_INDEX", "POPN", "EQ", "TRUE", "FALSE", "NOT",
    ]  # fmt: skip
    assert [opcodes.NAMES[n] for n in (44, 45, 46, 47, 48)] == ["MOD", "NE", "LE", "GT", "GE"]


def test_the_stack_is_empty_after_a_run_and_after_an_error():
    session, _ = run(
        "fn f(a) { let b = a; return b; } { let x = f(1); for i in 0..3 { let y = i; } }"
    )
    assert session.vm.stack == [] and session.vm.frames == [] and session.vm.open_upvalues == {}
    session = Session(Options(), lambda text: None)
    with pytest.raises(Exception, match="division"):
        session.run("fn f() { let a = [1]; return fn() { return a; }(1 / 0); } f();")
    assert session.vm.stack == [] and session.vm.frames == []
    session.run("print 1;")  # still usable


def test_instruction_counts_are_exact():
    counts = count_instructions("let i = 0; while i < 10 { i = i + 1; }")
    assert counts == {
        "CONST": 12, "DEFINE_GLOBAL": 1, "GET_GLOBAL": 21, "JUMP_IF_NOT_LT": 11,
        "ADD_CONST": 10, "SET_GLOBAL": 10, "POP": 10, "LOOP": 10, "NIL": 1, "RETURN": 1,
    }  # fmt: skip
    plain = Options(fold=False, peephole=False, superinstructions=False)
    source = "fn f() { let t = 0; for i in 0..100 { t = t + i; } return t; } print f();"
    assert sum(count_instructions(source, plain).values()) > 1.5 * sum(
        count_instructions(source).values()
    )


def test_garbage_is_collected_and_live_objects_survive():
    program = """
    class Node { init(v) { this.v = v; this.next = nil; } }
    let keep = Node(0);
    let tail = keep;
    for i in 1..3000 {
      let junk = [Node(i), [i, i]];
      if i % 100 == 0 { tail.next = Node(i); tail = tail.next; }
    }
    let n = 0; let walk = keep;
    while walk != nil { n = n + 1; walk = walk.next; }
    print n;
    """
    session, lines = run(program)
    stats = session.vm.heap.stats()
    assert lines == ["30"]
    assert stats["collections"] >= 3
    assert stats["allocated"] > 9000 and stats["freed"] > 8000
    assert stats["peak_live"] <= 2 * INITIAL_THRESHOLD + 64
    assert stats["live"] < stats["allocated"] // 4


def test_freed_objects_are_emptied():
    session = Session(Options(), lambda text: None)
    session.run("let a = [1, 2, 3]; class C {} let c = C(); c.f = a;")
    a = next(o for o in session.vm.heap.objects if isinstance(o, ObjList))
    c = next(o for o in session.vm.heap.objects if isinstance(o, ObjInstance))
    session.run("a = nil; c = nil;", repl=True)
    assert session.vm.heap.collect() >= 2  # the list, the instance, and old script closures
    assert a.items is None and c.fields is None and c.klass is None


def test_the_collector_reclaims_cycles_without_help_from_python():
    # Each turn builds two objects that point at each other and drops them.
    program = """
    class Pair { init() { this.other = nil; } }
    for i in 0..4000 { let a = Pair(); let b = Pair(); a.other = b; b.other = a; }
    """
    gc.collect()
    gc.disable()  # Python's own cycle collector is off: only ours can free these
    try:
        session = Session(Options(), lambda text: None)
        session.run(program)
        freed_by_us = session.vm.heap.stats()["freed"]
        left_for_python = gc.collect()
        # Same program with our collector effectively off: Python finds the cycles instead.
        lazy = Session(Options(), lambda text: None)
        lazy.vm.heap.threshold = lazy.vm.heap.next_gc = 10**9
        lazy.run(program)
        assert lazy.vm.heap.stats()["freed"] == 0
        lazy.vm.heap.objects.clear()
        left_without_us = gc.collect()
    finally:
        gc.enable()
    assert freed_by_us > 6000
    assert left_without_us > 8000
    assert left_for_python < left_without_us // 3


def test_stress_mode_collects_before_every_allocation():
    session, lines = run(
        "let xs = []; for i in 0..50 { push(xs, [i]); } print len(xs);", gc_stress=True
    )
    stats = session.vm.heap.stats()
    assert lines == ["50"]
    assert stats["collections"] == stats["allocated"]
    assert stats["freed"] == 0


def test_closures_and_open_upvalues_survive_stress_collection():
    program = """
    fn make() {
      let items = [[1], [2]];
      let get = fn() { return items; };
      let junk = [[9], [9], [9]];
      return [get, fn() { push(items, [len(items) + 1]); return get(); }];
    }
    let pair = make();
    for i in 0..5 { let waste = [[i], [i]]; }
    print pair[1](); print pair[0]();
    """
    _, lines = run(program, gc_stress=True)
    assert lines == ["[[1], [2], [3]]", "[[1], [2], [3]]"]


def test_objects_only_reachable_from_a_running_method_survive():
    program = """
    class Maker {
      build(n) { let out = []; for i in 0..n { push(out, [i, [i]]); } return out; }
    }
    print Maker().build(4);
    let m = Maker().build;
    print m(2);
    """
    _, lines = run(program, gc_stress=True)
    assert lines == ["[[0, [0]], [1, [1]], [2, [2]], [3, [3]]]", "[[0, [0]], [1, [1]]]"]


def test_a_repl_session_keeps_objects_alive_between_inputs():
    lines: list[str] = []
    session = Session(Options(gc_stress=True), lines.append)
    session.run("let xs = [[1], [2]]; fn first() { return xs[0]; }")
    session.run("let ys = [[3]]; for i in 0..20 { let t = [i]; }")
    session.run("print first(); print ys;")
    assert "".join(lines).splitlines() == ["[1]", "[[3]]"]


def test_using_a_freed_object_is_reported_as_an_internal_error():
    # With a planted collector bug the VM must fail loudly, never silently.
    program = "class Box {} let b = Box(); b.items = [1, 2]; let junk = [[0]]; print len(b.items);"
    with faults.planted("gc-skip-fields"), pytest.raises(InternalError):
        run(program, gc_stress=True)
    assert run(program, gc_stress=True)[1] == ["2"]


def test_planted_bug_names_are_checked():
    with pytest.raises(ValueError, match="unknown planted bug"), faults.planted("no-such-bug"):
        pass
    assert not faults.enabled("fold-sub-swap")
