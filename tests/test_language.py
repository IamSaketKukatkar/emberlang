"""What programs mean. Every assertion here is checked on all eight engine
configurations at once (see helpers.run_all)."""

import pytest

from .helpers import out


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("1 + 2", "3"),
        ("7 - 10", "-3"),
        ("6 * 7", "42"),
        ("7 / 2", "3.5"),
        ("6 / 3", "2.0"),
        ("7 % 3", "1"),
        ("-7 % 3", "2"),
        ("7.5 % 2", "1.5"),
        ("1 + 2.0", "3.0"),
        ("0.1 + 0.2", "0.30000000000000004"),
        ("-0.0", "-0.0"),
        ("0.0 * -1", "-0.0"),
        ("2 * 3 + 4 * 5", "26"),
        ("-(3 - 5)", "2"),
        ("99999999999 * 99999999999", "9999999999800000000001"),
        ("1 / 3 * 3", "1.0"),
        ('"ab" + "cd"', "abcd"),
        ('"" + ""', ""),
        ("1 < 2", "true"),
        ("2 <= 2", "true"),
        ("3 > 4", "false"),
        ("4 >= 5", "false"),
        ("1 < 1.5", "true"),
        ('"apple" < "banana"', "true"),
        ('"b" >= "a"', "true"),
        ("1 == 1.0", "true"),
        ("1 == true", "false"),
        ("0 == false", "false"),
        ("nil == false", "false"),
        ("nil == nil", "true"),
        ('"1" == 1', "false"),
        ('"a" == "a"', "true"),
        ("1 != 2", "true"),
        ("[] == []", "false"),
        ("!nil", "true"),
        ("!0", "false"),
        ('!""', "false"),
        ("!!false", "false"),
        ("nil or 3", "3"),
        ("false or nil", "nil"),
        ("0 or 3", "0"),
        ("nil and 3", "nil"),
        ("1 and 2", "2"),
        ("true and false or 7", "7"),
        ("1000000 * 1000000 == 1000000000000", "true"),
    ],
)
def test_expressions(expression, expected):
    assert out(f"print {expression};") == [expected]
    # The same thing with the operands in variables, so the folder cannot do the work.
    assert out(f"fn id(x) {{ return x; }} print id({expression});") == [expected]


def test_printing_every_kind_of_value():
    program = """
    class Point { m() {} }
    fn f() {}
    print nil; print true; print 12; print 1.0; print 1.5; print "text";
    print [1, "two", [3.0, nil], true]; print f; print fn() {}; print Point;
    print Point(); print Point().m; print len;
    """
    assert out(program) == [
        "nil",
        "true",
        "12",
        "1.0",
        "1.5",
        "text",
        "[1, two, [3.0, nil], true]",
        "<fn f>",
        "<fn>",
        "<class Point>",
        "<Point instance>",
        "<fn m>",
        "<native fn len>",
    ]


def test_float_edge_values_print_like_python():
    program = """
    let big = 1.0;
    for i in 0..400 { big = big * 10; }
    print big; print -big; print big - big; print 1 / big;
    print 10000000000000000.0; print 0.00001;
    """
    assert out(program) == ["inf", "-inf", "nan", "0.0", "1e+16", "1e-05"]


def test_nan_is_not_equal_to_itself():
    program = """
    let inf = 1.0; for i in 0..400 { inf = inf * 10; }
    let nan = inf - inf;
    print nan == nan; print nan != nan; print nan < 1; print nan >= 1;
    if nan < 1 { print "yes"; } else { print "no"; }
    if nan >= 1 { print "yes"; } else { print "no"; }
    """
    assert out(program) == ["false", "true", "false", "false", "no", "no"]


def test_unicode_strings():
    program = """
    let s = "héllo \U0001f525 世界";
    print s; print len(s); print s[6]; print s + "!"; print "\\u{1F525}" == s[6];
    """
    assert out(program) == [
        "héllo \U0001f525 世界",
        "10",
        "\U0001f525",
        "héllo \U0001f525 世界!",
        "true",
    ]


def test_variables_and_assignment():
    program = """
    let a; print a;
    let b = 1; b = b + 1; print b;
    let c = b = 10; print b + c;
    { let d = 5; d = d * d; print d; }
    """
    assert out(program) == ["nil", "2", "20", "25"]


def test_if_else_chains():
    program = """
    fn size(n) {
      if n < 10 { return "small"; } else if n < 100 { return "medium"; } else { return "large"; }
    }
    print size(5); print size(50); print size(500);
    if nil { print "no"; }
    if 0 { print "zero is true"; }
    """
    assert out(program) == ["small", "medium", "large", "zero is true"]


def test_while_with_break_and_continue():
    program = """
    let i = 0; let seen = [];
    while true {
      i = i + 1;
      if i > 8 { break; }
      if i % 2 == 0 { continue; }
      let label = "n" + str(i);
      push(seen, label);
    }
    print seen; print i;
    let j = 0;
    while !(j >= 3) { j = j + 1; }
    print j;
    while false { print "never"; }
    """
    assert out(program) == ["[n1, n3, n5, n7]", "9", "3"]


def test_for_ranges():
    program = """
    for i in 0..3 { print i; }
    for i in 3..3 { print "empty"; }
    for i in 5..2 { print "backwards"; }
    let total = 0;
    for i in 1..101 { total = total + i; }
    print total;
    for i in -2..1 { print i; }
    let n = 2;
    for i in n..n * 2 { n = 100; print i; }
    """
    assert out(program) == ["0", "1", "2", "5050", "-2", "-1", "0", "2", "3"]


def test_assigning_to_the_loop_variable_does_not_change_the_loop():
    assert out("for i in 0..3 { print i; i = 10; }") == ["0", "1", "2"]


def test_break_and_continue_in_for_loops_with_locals_in_scope():
    program = """
    let found = [];
    for i in 0..10 {
      let double = i * 2;
      if i == 2 { continue; }
      { let inner = double + 1; if inner > 11 { break; } }
      push(found, double);
    }
    print found;
    for a in 0..3 { for b in 0..3 { if b == a { break; } print str(a) + str(b); } }
    """
    assert out(program) == ["[0, 2, 6, 8, 10]", "10", "20", "21"]


def test_functions():
    program = """
    fn add(a, b) { return a + b; }
    fn nothing() { }
    fn early(n) { if n > 0 { return "positive"; } return; }
    print add(1, 2); print nothing(); print early(1); print early(-1);
    let f = add; print f(f(1, 2), 3);
    print (fn(x) { return x * x; })(7);
    fn apply(g, v) { return g(v); }
    print apply(fn(v) { return v + "!"; }, "hey");
    """
    assert out(program) == ["3", "nil", "positive", "nil", "6", "49", "hey!"]


def test_recursion():
    program = """
    fn fib(n) { if n < 2 { return n; } return fib(n - 1) + fib(n - 2); }
    fn depth(n) { if n == 0 { return 0; } return 1 + depth(n - 1); }
    print fib(15); print depth(150);
    """
    assert out(program) == ["610", "150"]


def test_closures_capture_variables_not_values():
    program = """
    fn counter() {
      let count = 0;
      fn increment() { count = count + 1; return count; }
      return increment;
    }
    let a = counter(); let b = counter();
    print a(); print a(); print b(); print a();
    """
    assert out(program) == ["1", "2", "1", "3"]


def test_two_closures_share_one_variable():
    program = """
    fn pair() {
      let value = 0;
      return [fn() { return value; }, fn(v) { value = v; }];
    }
    let p = pair();
    p[1](42); print p[0]();
    p[1]("changed"); print p[0]();
    """
    assert out(program) == ["42", "changed"]


def test_each_loop_turn_gets_its_own_variable():
    program = """
    let fs = [];
    for i in 0..3 { let sq = i * i; push(fs, fn() { return str(i) + ":" + str(sq); }); }
    for j in 0..len(fs) { print fs[j](); }
    let gs = [];
    let k = 0;
    while k < 3 { let copy = k; push(gs, fn() { return copy; }); k = k + 1; }
    print gs[0]() + gs[1]() + gs[2]();
    """
    assert out(program) == ["0:0", "1:1", "2:4", "3"]


def test_closure_captured_through_two_levels_and_after_break():
    program = """
    fn outer() {
      let x = "outer";
      fn middle() { fn inner() { return x; } x = x + "+"; return inner; }
      return middle();
    }
    print outer()();
    let keep;
    for i in 0..5 { let v = i * 3; if i == 2 { keep = fn() { return v; }; break; } }
    print keep();
    let later;
    for i in 0..3 { let w = i + 100; later = fn() { return w; }; if i < 5 { continue; } }
    print later();
    """
    assert out(program) == ["outer+", "6", "102"]


def test_closure_over_a_parameter_and_a_block_local():
    program = """
    fn adder(n) { return fn(x) { return x + n; }; }
    let add5 = adder(5); let add9 = adder(9);
    print add5(1) + add9(1);
    let f;
    { let hidden = "kept alive"; f = fn() { return hidden; }; }
    { let other = "different slot"; print other; }
    print f();
    """
    assert out(program) == ["16", "different slot", "kept alive"]


def test_classes_fields_and_methods():
    program = """
    class Counter {
      init(start) { this.n = start; }
      bump() { this.n = this.n + 1; return this; }
      value() { return this.n; }
    }
    let c = Counter(10);
    print c.bump().bump().value();
    c.extra = "added later"; print c.extra;
    print c.n;
    class Empty {}
    let e = Empty(); e.x = 1; print e.x; print Empty() == Empty(); print e == e;
    """
    assert out(program) == ["12", "added later", "12", "1", "false", "true"]


def test_init_returns_the_instance_even_on_an_early_return():
    program = """
    class A { init(n) { this.n = n; if n > 0 { return; } this.n = "not positive"; } }
    print A(5).n; print A(-1).n; print A(1).init(7).n;
    """
    assert out(program) == ["5", "not positive", "7"]


def test_bound_methods_remember_their_instance():
    program = """
    class Greeter { init(name) { this.name = name; } hi() { return "hi " + this.name; } }
    let g = Greeter("Asha");
    let m = g.hi;
    g = nil;
    print m(); print type(m);
    let h = Greeter("Bo");
    h.hi = fn() { return "replaced"; };
    print h.hi();
    """
    assert out(program) == ["hi Asha", "function", "replaced"]


def test_inheritance_and_super():
    program = """
    class Shape {
      init(name) { this.name = name; }
      area() { return 0; }
      describe() { return this.name + " with area " + str(this.area()); }
    }
    class Rect < Shape {
      init(w, h) { super.init("rect"); this.w = w; this.h = h; }
      area() { return this.w * this.h; }
    }
    class Square < Rect {
      init(side) { super.init(side, side); this.name = "square"; }
      describe() { return "a " + super.describe(); }
    }
    print Shape("blob").describe(); print Rect(2, 3).describe(); print Square(4).describe();
    """
    assert out(program) == ["blob with area 0", "rect with area 6", "a square with area 16"]


def test_inherited_init_and_methods_closing_over_this():
    program = """
    class Base { init(v) { this.v = v; } getter() { return fn() { return this.v; }; } }
    class Child < Base {}
    let g = Child(9).getter();
    print g();
    """
    assert out(program) == ["9"]


def test_classes_can_be_local_and_capture_their_surroundings():
    program = """
    fn make(prefix) {
      class Local { name() { return prefix + "!"; } }
      class Sub < Local { name() { return super.name() + "?"; } }
      return Sub();
    }
    print make("a").name(); print make("b").name();
    """
    assert out(program) == ["a!?", "b!?"]


def test_method_call_looks_the_method_up_after_the_arguments_run():
    # The receiver is evaluated first, then the arguments, then the lookup.
    program = """
    class Box { get() { return "method"; } }
    let b = Box();
    fn sneak() { b.get = fn(x) { return "field"; }; return 0; }
    print b.get(sneak());
    """
    assert out(program) == ["field"]


def test_lists():
    program = """
    let xs = [3, 1, 2];
    push(xs, 9); print xs; print len(xs); print pop(xs); print xs[0] + xs[2];
    xs[1] = "one"; print xs;
    let grid = [[1, 2], [3, 4]];
    grid[1][0] = 30; print grid; print grid[1][0] + grid[0][1];
    let same = xs; push(same, nil); print len(xs);
    print "abc"[1]; print len("");
    """
    assert out(program) == [
        "[3, 1, 2, 9]",
        "4",
        "9",
        "5",
        "[3, one, 2]",
        "[[1, 2], [30, 4]]",
        "32",
        "4",
        "b",
        "0",
    ]


def test_a_list_that_contains_itself_prints_without_looping():
    assert out("let a = [1]; push(a, a); print a; let b = [a, a]; print b;") == [
        "[1, [...]]",
        "[[1, [...]], [1, [...]]]",
    ]


def test_very_deep_lists_are_cut_off_when_printed():
    program = "let a = []; for i in 0..40 { a = [a]; } print a;"
    assert out(program) == ["[" * 32 + "[...]" + "]" * 32]


def test_built_in_functions():
    program = """
    print str(12) + str(1.5) + str(nil) + str(true) + str([1]);
    print floor(3.9); print floor(-3.1); print floor(7); print type(floor(2.0));
    print sqrt(16); print sqrt(2.0); print type(clock());
    print type(nil) + " " + type(1) + " " + type(1.0) + " " + type("") + " " + type([]);
    class K {} print type(K) + " " + type(K()) + " " + type(len) + " " + type(fn() {});
    """
    assert out(program) == [
        "121.5niltrue[1]",
        "3",
        "-4",
        "7",
        "int",
        "4.0",
        "1.4142135623730951",
        "float",
        "nil int float string list",
        "class instance function function",
    ]


def test_evaluation_order_is_left_to_right():
    program = """
    let log = [];
    fn note(x) { push(log, x); return x; }
    let ignored = note(1) + note(2) * note(3);
    let xs = [note(4), note(5)];
    fn three(a, b, c) { return 0; }
    three(note(6), note(7), note(8));
    xs[note(0)] = note(9);
    print log;
    """
    assert out(program) == ["[1, 2, 3, 4, 5, 6, 7, 8, 0, 9]"]


def test_logical_operators_short_circuit():
    program = """
    fn boom() { print "evaluated"; return true; }
    print false and boom(); print true or boom(); print nil or boom();
    """
    assert out(program) == ["false", "true", "evaluated", "true"]


def test_integers_do_not_overflow():
    program = "let n = 1; for i in 0..100 { n = n * 2; } print n; print n * n > n;"
    assert out(program) == ["1267650600228229401496703205376", "true"]


def test_empty_program_and_comment_only_program():
    assert out("") == []
    assert out("// nothing here\n/* at all */") == []


def test_code_after_return_and_break_is_harmless():
    program = """
    fn f() { return 1; print "dead"; }
    print f();
    while true { break; print "dead"; }
    for i in 0..2 { continue; print "dead"; }
    print "end";
    """
    assert out(program) == ["1", "end"]


def test_statement_expressions_with_no_effect():
    assert out('let a = 1; a; 1; "s"; nil; true; [a]; fn() {}; print a;') == ["1"]


def test_a_long_program_with_windows_line_endings():
    source = "let total = 0;\r\n" + "total = total + 1;\r\n" * 3000 + "print total;\r\n"
    assert out(source) == ["3000"]
