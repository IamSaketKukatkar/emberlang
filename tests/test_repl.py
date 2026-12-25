"""The interactive prompt, driven by scripted input."""

import pytest

from emberlang.repl import repl
from emberlang.runner import Options, Session


def session_with(lines, engine="vm"):
    shown: list[str] = []
    printed: list[str] = []
    pending = iter(lines)

    def read(prompt):
        try:
            item = next(pending)
        except StopIteration:
            raise EOFError from None
        if isinstance(item, BaseException):
            raise item
        shown.append(prompt + item)
        return item

    session = Session(Options(engine=engine), printed.append)
    code = repl(session, read, shown.append)
    return code, shown, "".join(printed).splitlines()


@pytest.mark.parametrize("engine", ["vm", "tree"])
def test_expressions_are_echoed_and_state_is_kept(engine):
    code, _, printed = session_with(
        [
            "let a = 20;",
            "a + 1",
            "fn twice(x) { return x * 2; }",
            "twice(a) + 2",
            "a = a + 1;",
            "a",
            '"s"',
        ],
        engine,
    )
    assert code == 0
    assert printed == ["21", "42", "21", "s"]


@pytest.mark.parametrize("engine", ["vm", "tree"])
def test_unfinished_input_continues_on_the_next_line(engine):
    code, shown, printed = session_with(
        [
            "fn area(w, h) {",
            "  return w * h;",
            "}",
            "area(3, 4)",
            "print [1,",
            "2];",
            'print "open',
            "/* note",
            "*/ 7",
        ],
        engine,
    )
    assert printed == ["12", "[1, 2]", "7"]
    assert shown[2].startswith("...> ") and shown[4].startswith("ember> ")
    assert any("this string is never closed" in line for line in shown)


def test_errors_do_not_end_the_session_or_lose_definitions():
    _, shown, printed = session_with(
        [
            "let xs = [1, 2];",
            "xs[5]",
            "print nope;",
            "let y = ;",
            "push(xs, 3);",
            "xs",
            "let later = 1; print missing;",
            "later",
        ]
    )
    text = "\n".join(shown)
    assert printed == ["[1, 2, 3]"]
    assert "runtime error: index 5 is out of range for length 2" in text
    assert "error: undefined variable 'nope'" in text
    assert "error: expected an expression but found ';'" in text
    assert "  --> <repl>:1:3" in text
    assert "undefined variable 'later'" in text  # the failed line declared nothing


def test_redefinition_is_allowed_at_the_prompt():
    _, _, printed = session_with(
        ["let a = 1;", "let a = 2;", "a", "fn f() { return 1; }", "fn f() { return 2; }", "f()"]
    )
    assert printed == ["2", "2"]


def test_closures_survive_between_inputs_and_after_an_error():
    _, shown, printed = session_with(
        [
            "fn counter() { let n = 0; return fn() { n = n + 1; return n; }; }",
            "let c = counter();",
            "c()",
            "c() / 0",
            "c()",
        ]
    )
    assert printed == ["1", "3"]
    assert any("division by zero" in line for line in shown)


def test_commands_blank_lines_and_cancelling():
    code, shown, printed = session_with(
        [
            ".help",
            "",
            "   ",
            ".stats",
            "fn f() {",
            "",
            "1 + 1",
            KeyboardInterrupt(),
            "2 + 2",
            ".quit",
            "never",
        ]
    )
    text = "\n".join(shown)
    assert code == 0 and printed == ["2", "4"]
    assert ".quit" in text and "collections:" in text and text.count("(input cancelled)") == 2
    assert "never" not in text
    _, shown, _ = session_with([".stats"], engine="tree")
    assert "no collector of its own" in "\n".join(shown)


def test_ctrl_c_while_running_resets_the_vm():
    shown: list[str] = []
    session = Session(Options(), lambda text: None)

    def write(text):
        raise KeyboardInterrupt

    session.vm.write = write
    feed = iter(["fn f() { let a = [1]; print a; } f();", "1"])

    def read(prompt):
        try:
            return next(feed)
        except StopIteration:
            raise EOFError from None

    assert repl(session, read, shown.append) == 0
    assert "(interrupted)" in "\n".join(shown)
    assert session.vm.stack == [] and session.vm.frames == []
