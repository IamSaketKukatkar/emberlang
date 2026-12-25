import sys

import pytest

from emberlang import syntax as S
from emberlang.errors import CompileError
from emberlang.lexer import tokenize
from emberlang.parser import MAX_DEPTH, parse

from .helpers import compile_errors, out


def tree(source):
    return parse(tokenize(source))


def show(node):
    """A bracketed rendering of an expression, to check how it was grouped."""
    if isinstance(node, S.Literal):
        return repr(node.value)
    if isinstance(node, S.Variable):
        return node.name
    if isinstance(node, S.Binary | S.Logical):
        return f"({show(node.left)} {node.op} {show(node.right)})"
    if isinstance(node, S.Unary):
        return f"({node.op}{show(node.operand)})"
    if isinstance(node, S.Assign):
        return f"({node.name} = {show(node.value)})"
    if isinstance(node, S.Call):
        return f"{show(node.callee)}({', '.join(show(a) for a in node.args)})"
    if isinstance(node, S.Get):
        return f"{show(node.obj)}.{node.name}"
    if isinstance(node, S.Index):
        return f"{show(node.obj)}[{show(node.index)}]"
    raise AssertionError(type(node))


def grouped(expression):
    (statement,) = tree(expression + ";")
    return show(statement.expr)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("1 + 2 * 3", "(1 + (2 * 3))"),
        ("1 * 2 + 3", "((1 * 2) + 3)"),
        ("1 - 2 - 3", "((1 - 2) - 3)"),
        ("8 / 4 / 2", "((8 / 4) / 2)"),
        ("-a * b", "((-a) * b)"),
        ("!a == b", "((!a) == b)"),
        ("- -a", "(-(-a))"),
        ("a < b == c > d", "((a < b) == (c > d))"),
        ("a or b and c", "(a or (b and c))"),
        ("a and b or c and d", "((a and b) or (c and d))"),
        ("a == b and c != d", "((a == b) and (c != d))"),
        ("a = b = c", "(a = (b = c))"),
        ("a = b or c", "(a = (b or c))"),
        ("(1 + 2) * 3", "((1 + 2) * 3)"),
        ("f(1)(2).g[3]", "f(1)(2).g[3]"),
        ("-f(x)", "(-f(x))"),
        ("a + b % c - d", "((a + (b % c)) - d)"),
    ],
)
def test_precedence_and_associativity(source, expected):
    assert grouped(source) == expected


def test_statement_kinds():
    program = tree(
        "let a = 1; fn f(x, y) { return x; } class C < D { init() {} m(a) {} }"
        " if a { } else if a { } else { } while a { break; continue; }"
        " for i in 0..3 { } print a; { } a;"
    )
    assert [type(s).__name__ for s in program] == [
        "Let",
        "FnDecl",
        "ClassDecl",
        "If",
        "While",
        "ForRange",
        "Print",
        "Block",
        "ExprStmt",
    ]
    assert [m.kind for m in program[2].methods] == ["init", "method"]
    assert isinstance(program[3].otherwise, S.If)


def test_a_condition_needs_no_brackets_but_a_body_needs_braces():
    assert out("let n = 3; if n > 2 and n < 5 { print 1; }") == ["1"]
    assert compile_errors("if true print 1;") == ["expected '{' but found 'print' at 1:9"]


def test_trailing_comma_in_a_list_is_allowed():
    assert out("print [1, 2,]; print []; print len([nil,]);") == ["[1, 2]", "[]", "1"]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("let = 3;", "expected a variable name but found '=' at 1:5"),
        ("let a = ;", "expected an expression but found ';' at 1:9"),
        ("print 1", "expected ';' after the value to print but found end of file at 1:8"),
        ("1 + 2 = 3;", "this is not something that can be assigned to at 1:7"),
        ("f() = 3;", "this is not something that can be assigned to at 1:5"),
        ("fn (a) {}", "expected ';' after the expression but found end of file at 1:10"),
        ("fn f(a b) {}", "expected ')' after the parameter list but found 'b' at 1:8"),
        ("class {}", "expected a class name but found '{' at 1:7"),
        ("class A { 1 }", "expected a method name but found '1' at 1:11"),
        ("for i 0..3 {}", "expected 'in' after the loop variable but found '0' at 1:7"),
        ("for i in 0 3 {}", "expected '..' between the range bounds but found '3' at 1:12"),
        ("print (1 + 2;", "expected ')' to close the bracket but found ';' at 1:13"),
        ("print [1, 2;", "expected ']' to close the list but found ';' at 1:12"),
        (
            "print super.x;",
            "expected '(' (super can only be used to call a method) but found ';' at 1:14",
        ),
        ("print a.;", "expected a property name after '.' but found ';' at 1:9"),
        ("}", "expected an expression but found '}' at 1:1"),
        ('print "a" "b";', "expected ';' after the value to print but found 'string' at 1:11"),
    ],
)
def test_syntax_errors_name_the_problem_and_the_place(source, expected):
    assert compile_errors(source)[0] == expected


def test_parser_recovers_and_reports_several_errors():
    errors = compile_errors("let a = ;\nprint 1;\nlet b = );\nprint 2;\nfn (;\n")
    assert [e.rsplit(" at ", 1)[1] for e in errors] == ["1:9", "3:9", "5:5"]


def test_error_list_is_capped():
    assert len(compile_errors("let ;\n" * 200)) == 20


@pytest.mark.parametrize(
    "source",
    [
        "(" * 5000 + "1" + ")" * 5000 + ";",
        "[" * 5000,
        "print " + "-" * 5000 + "1;",
        "print 1" + " + 1" * 5000 + ";",
        "print x" + ".y" * 5000 + ";",
        "{" * 5000,
        "if true {" * 3000,
        "if false { } else " * 3000 + "{ }",
        "fn f() { " * 3000,
        "a = " * 5000 + "1;",
    ],
)
def test_deep_nesting_is_a_clean_error_not_a_python_crash(source):
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)  # the default; other tests may have raised it
    try:
        assert compile_errors(source)[0].startswith("this code is nested too deeply")
    finally:
        sys.setrecursionlimit(limit)


def test_nesting_just_inside_the_limit_works():
    depth = MAX_DEPTH // 2 - 2
    assert out("print " + "(" * depth + "7" + ")" * depth + ";") == ["7"]
    assert out("print 0" + " + 1" * (MAX_DEPTH - 5) + ";") == [str(MAX_DEPTH - 5)]


def test_many_statements_are_not_nesting():
    assert len(out("print 1;\n" * 5000)) == 5000


def test_repl_mode_turns_a_bare_expression_into_a_print():
    (statement,) = parse(tokenize("1 + 2"), repl=True)
    assert isinstance(statement, S.Print)
    with pytest.raises(CompileError):
        parse(tokenize("1 + 2"))
