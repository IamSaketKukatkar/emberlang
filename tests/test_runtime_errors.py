"""Runtime errors: the message and the exact line and column, on every configuration."""

import pytest

from emberlang.errors import EmberRuntimeError, render
from emberlang.runner import Options, run_source

from .helpers import fails, run_all


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("print 1 / 0;", "division by zero at 1:9"),
        ("let z = 0; print 1.5 / z;", "division by zero at 1:22"),
        ("let z = 0; print 5 % z;", "division by zero at 1:20"),
        ("let z = 0.0; print 5 % z;", "division by zero at 1:22"),
        ('print 1 + "a";', "operands of '+' must be two numbers or two strings at 1:9"),
        ('let s = "a"; s = s + 1;', "operands of '+' must be two numbers or two strings at 1:20"),
        ("print true + true;", "operands of '+' must be two numbers or two strings at 1:12"),
        ("print nil - 1;", "operands of '-' must be numbers at 1:11"),
        ('print "a" * 2;', "operands of '*' must be numbers at 1:11"),
        ("print [] / 2;", "operands of '/' must be numbers at 1:10"),
        ('print 1 % "a";', "operands of '%' must be numbers at 1:9"),
        ('print 1 < "a";', "operands of '<' must be two numbers or two strings at 1:9"),
        ("print nil <= 1;", "operands of '<=' must be two numbers or two strings at 1:11"),
        ("print true > false;", "operands of '>' must be two numbers or two strings at 1:12"),
        ('print "a" >= 1;', "operands of '>=' must be two numbers or two strings at 1:11"),
        ("let n = nil; if n < 1 { }", "operands of '<' must be two numbers or two strings at 1:19"),
        (
            "let n = nil; if n <= 1 { }",
            "operands of '<=' must be two numbers or two strings at 1:19",
        ),
        ("let n = nil; if n > 1 { }", "operands of '>' must be two numbers or two strings at 1:19"),
        (
            "let n = nil; if n >= 1 { }",
            "operands of '>=' must be two numbers or two strings at 1:19",
        ),
        ('print -"a";', "operand of '-' must be a number at 1:7"),
        ("print -true;", "operand of '-' must be a number at 1:7"),
        ("let x = 3; x();", "only functions and classes can be called at 1:13"),
        ('"text"(1);', "only functions and classes can be called at 1:7"),
        ("fn f(a) {} f();", "expected 1 arguments but got 0 at 1:13"),
        ("fn f() {} f(1, 2);", "expected 0 arguments but got 2 at 1:12"),
        ("class A {} A(1);", "expected 0 arguments but got 1 at 1:13"),
        ("class A { init(a, b) {} } A(1);", "expected 2 arguments but got 1 at 1:28"),
        ("len();", "expected 1 arguments but got 0 at 1:4"),
        ("print len(5);", "len() needs a string or a list at 1:10"),
        ("push(1, 2);", "push() needs a list as its first argument at 1:5"),
        ('pop("s");', "pop() needs a list at 1:4"),
        ("pop([]);", "pop() from an empty list at 1:4"),
        ('floor("s");', "floor() needs a finite number at 1:6"),
        ("sqrt(-1);", "sqrt() needs a number that is not negative at 1:5"),
        ("sqrt(nil);", "sqrt() needs a number that is not negative at 1:5"),
        ("let x = 1; print x.field;", "only instances have properties at 1:20"),
        ("let x = nil; x.field = 1;", "only instances have fields at 1:16"),
        ("let x = nil; x.method(1);", "only instances have properties at 1:16"),
        ("class A {} print A().nope;", "undefined property 'nope' at 1:22"),
        ("class A {} A().nope(1);", "undefined property 'nope' at 1:16"),
        (
            "class A {} class B < A { m() { super.nope(); } } B().m();",
            "undefined property 'nope' at 1:38",
        ),
        ("let x = 5; class B < x {}", "a class can only inherit from another class at 1:22"),
        ("print 5[0];", "only lists and strings can be indexed at 1:8"),
        ('print [1]["0"];', "index must be an integer at 1:10"),
        ("print [1][1.0];", "index must be an integer at 1:10"),
        ("print [1, 2][2];", "index 2 is out of range for length 2 at 1:13"),
        ("print [1, 2][-1];", "index -1 is out of range for length 2 at 1:13"),
        ('print "abc"[3];', "index 3 is out of range for length 3 at 1:12"),
        ('let s = "abc"; s[0] = "x";', "only lists support assignment by index at 1:17"),
        ("let xs = []; xs[0] = 1;", "index 0 is out of range for length 0 at 1:16"),
        ("for i in 0..2.5 { }", "range bounds must be integers at 1:11"),
        ('for i in "a"..3 { }', "range bounds must be integers at 1:13"),
        ("fn f() { return f(); } f();", "stack overflow (too many nested calls) at 1:18"),
    ],
)
def test_runtime_errors(source, expected):
    assert fails(source) == expected


def test_output_before_the_error_is_kept():
    result = run_all('print "one";\nprint "two";\nprint 1 / 0;\nprint "never";')
    assert result.output == "one\ntwo\n"
    assert result.detail == "division by zero at 3:9"


def test_error_on_a_later_line_of_a_multi_line_expression():
    assert fails("let total = 1 +\n  2 +\n  nil;") == (
        "operands of '+' must be two numbers or two strings at 2:5"
    )


def test_side_effects_before_a_failing_operation_still_happen():
    # Both operands run before the type check; arguments run before the callee check.
    program = """
    fn loud(x) { print x; return x; }
    print loud(1) + loud("a");
    """
    assert run_all(program).output == "1\na\n"
    assert run_all("fn loud(x) { print x; return x; } nil(loud(1), loud(2));").output == "1\n2\n"
    assert run_all("fn loud(x) { print x; return x; } nil.m(loud(1));").output == "1\n"
    assert run_all("fn loud(x) { print x; return x; } loud(nil).f = loud(2);").output == "nil\n2\n"


def test_numbers_too_large_for_a_float():
    program = "let n = 1; for i in 0..1100 { n = n * 2; } print n / 3;"
    assert fails(program) == "number is out of range at 1:52"
    assert fails("let n = 1; for i in 0..1100 { n = n * 2; } print n + 0.5;") == (
        "number is out of range at 1:52"
    )
    assert fails("let n = 1; for i in 0..1100 { n = n * 2; } sqrt(n);") == (
        "number is out of range at 1:48"
    )


def test_integers_too_large_to_print():
    program = "let n = 7; for i in 0..14 { n = n * n; }\nprint n;"
    assert fails(program) == "integer is too large to turn into text at 2:1"
    assert fails("let n = 7; for i in 0..14 { n = n * n; }\nlet s = str(n);") == (
        "integer is too large to turn into text at 2:12"
    )


def test_strings_have_a_maximum_length():
    program = 'let s = "0123456789abcdef";\nfor i in 0..30 { s = s + s; }'
    assert fails(program) == "string is too long at 2:24"


def test_step_limit_stops_both_engines_at_the_same_point():
    result = run_all("let i = 0; while true { i = i + 1; print i; }", max_steps=50)
    assert result.status == "step-limit"
    assert result.output.count("\n") == 51
    result = run_all("fn f(n) { print n; return f(n + 1) + f(n + 2); } f(0);", max_steps=120)
    assert result.status == "step-limit"


def test_the_vm_reports_the_chain_of_calls():
    program = "fn a() { return b(); }\nfn b() { return c(); }\nfn c() { return 1 / 0; }\na();"
    with pytest.raises(EmberRuntimeError) as info:
        run_source(program, Options(), lambda text: None)
    assert info.value.trace == [("c", 3), ("b", 2), ("a", 1), ("<script>", 4)]


def test_caret_points_at_the_column():
    source = "let a = 1;\nprint a +\tnil;\n"
    text = render("runtime error", "bad", 2, 9, source, "demo.ember")
    assert text.splitlines() == [
        "runtime error: bad",
        "  --> demo.ember:2:9",
        "   |",
        " 2 | print a +\tnil;",
        "   |         ^",
    ]


def test_caret_rendering_copes_with_odd_input():
    assert render("error", "m", 0, 0, "", "f") == "error: m"
    assert render("error", "m", 9, 1, "one line", "f").splitlines() == ["error: m", "  --> f:9:1"]
    long_line = "x" * 500 + "@" + "y" * 500
    shown = render("error", "m", 1, 501, long_line, "f").splitlines()
    assert len(shown[3]) < 140 and shown[4].index("^") == shown[3].index("@")
    assert "\x1b" not in render("error", "m", 1, 2, "a\x1b[31mb", "f")
    assert render("error", "m", 1, 3, "ab\r", "f").splitlines()[3] == " 1 | ab"
