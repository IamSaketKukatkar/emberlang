import pytest

from .helpers import compile_errors, fails, out


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("print x;", "undefined variable 'x' at 1:7"),
        ("x = 1;", "undefined variable 'x' at 1:1"),
        ("{ let a = 1; } print a;", "undefined variable 'a' at 1:22"),
        ("fn f() { let a = 1; } print a;", "undefined variable 'a' at 1:29"),
        ("for i in 0..2 { } print i;", "undefined variable 'i' at 1:25"),
        ("let a = 1; let a = 2;", "'a' is already defined at 1:16"),
        ("fn f() {} class f {}", "'f' is already defined at 1:17"),
        ("{ let a = 1; let a = 2; }", "'a' is already declared in this scope at 1:18"),
        ("fn f(a, a) {}", "'a' is already declared in this scope at 1:4"),
        ("fn f(a) { let a = 1; }", "'a' is already declared in this scope at 1:15"),
        ("return 1;", "'return' can only be used inside a function at 1:1"),
        ("break;", "'break' can only be used inside a loop at 1:1"),
        ("continue;", "'continue' can only be used inside a loop at 1:1"),
        ("while true { fn f() { break; } }", "'break' can only be used inside a loop at 1:23"),
        ("print this;", "'this' can only be used inside a method at 1:7"),
        ("fn f() { return this; }", "'this' can only be used inside a method at 1:17"),
        (
            "class A { m() { super.m(); } }",
            "'super' can only be used in a class that has a superclass at 1:23",
        ),
        ("super.m();", "'super' can only be used in a class that has a superclass at 1:7"),
        ("class A < A {}", "a class cannot inherit from itself at 1:11"),
        ("class A { init() { return 1; } }", "'init' cannot return a value at 1:20"),
        ("class A { m() {} m() {} }", "method 'm' is defined twice at 1:18"),
    ],
)
def test_static_errors(source, expected):
    assert compile_errors(source) == [expected]


def test_several_static_errors_in_one_run():
    assert len(compile_errors("print a; print b; return; break;")) == 4


def test_top_level_functions_can_call_each_other_in_any_order():
    program = """
    fn is_even(n) { if n == 0 { return true; } return is_odd(n - 1); }
    fn is_odd(n) { if n == 0 { return false; } return is_even(n - 1); }
    print is_even(10); print is_odd(7);
    """
    assert out(program) == ["true", "true"]


def test_using_a_global_before_its_definition_runs_is_a_runtime_error():
    assert fails("print a;\nlet a = 1;") == "global 'a' is used before it is defined at 1:7"
    assert fails("a = 2;\nlet a = 1;") == "global 'a' is used before it is defined at 1:1"
    assert fails("fn f() { return g; }\nprint f();\nlet g = 1;").startswith("global 'g' is used")


def test_a_closure_keeps_the_variable_it_was_written_against():
    # The inner 'a' declared later must not hijack f's reference to the outer one.
    program = """
    let a = "global";
    {
      fn f() { return a; }
      print f();
      let a = "block";
      print f();
      print a;
    }
    """
    assert out(program) == ["global", "global", "block"]


def test_shadowing_in_nested_scopes():
    program = """
    let a = 1;
    {
      let a = a + 10;
      { let a = a + 100; print a; }
      print a;
    }
    print a;
    fn f(a) { { let a = a * 2; return a; } }
    print f(21);
    """
    assert out(program) == ["111", "11", "1", "42"]


def test_a_local_function_can_call_itself():
    assert out(
        "{ fn fact(n) { if n < 2 { return 1; } return n * fact(n - 1); } print fact(10); }"
    ) == ["3628800"]


def test_built_in_names_can_be_shadowed():
    assert out("{ let len = 5; print len; } print len([1]);") == ["5", "1"]
    assert out("fn len(x) { return 99; } print len([]);") == ["99"]


def test_a_failed_compile_leaves_no_globals_behind():
    from emberlang.errors import CompileError
    from emberlang.resolver import GlobalTable
    from emberlang.runner import front_end

    table = GlobalTable()
    before = list(table.names)
    with pytest.raises(CompileError):
        front_end("let fresh = 1; print missing;", table)
    assert table.names == before
