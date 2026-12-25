"""The command line: every command, the exit codes, and awkward files."""

import io
import json
import os
import subprocess
import sys

import pytest

from emberlang import __version__, cli


def ember(*args, stdin: str | None = None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin.encode("utf-8"))))
    return cli.main([str(a) for a in args])


@pytest.fixture
def program(tmp_path):
    def write(text: str, name: str = "prog.ember", raw: bytes | None = None):
        path = tmp_path / name
        path.write_bytes(raw if raw is not None else text.encode("utf-8"))
        return path

    return write


# --- run ----------------------------------------------------------------------------


def test_run_prints_output_and_exits_zero(program, capsys):
    assert ember("run", program('print "hello"; print 1 + 2;')) == 0
    assert capsys.readouterr().out == "hello\n3\n"


@pytest.mark.parametrize(
    "flags",
    [
        ["--engine", "tree"],
        ["--no-fold"],
        ["--no-peephole", "--no-super"],
        ["--gc-stress"],
        ["--no-fold", "--no-peephole", "--no-super", "--gc-stress"],
    ],
)
def test_run_gives_the_same_output_under_every_flag(program, capsys, flags):
    path = program(
        "let t = 0; for i in 0..50 { t = t + [i][0] * 2; } print t; print (fn() { return t; })();"
    )
    assert ember("run", path, *flags) == 0
    assert capsys.readouterr().out == "2450\n2450\n"


def test_run_from_standard_input(capsys, monkeypatch):
    assert ember("run", "-", stdin='print "hé \U0001f525";', monkeypatch=monkeypatch) == 0
    assert capsys.readouterr().out == "hé \U0001f525\n"


def test_compile_error_shows_the_line_and_a_caret_and_exits_one(program, capsys):
    path = program("let a = 1;\nprint a +;\n")
    assert ember("run", path) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "error: expected an expression but found ';'",
        f"  --> {path}:2:10",
        "   |",
        " 2 | print a +;",
        "   |          ^",
    ]


def test_runtime_error_keeps_earlier_output_and_exits_one(program, capsys):
    path = program('print "before";\nfn f(x) { return 1 / x; }\nprint f(0);\n')
    assert ember("run", path) == 1
    captured = capsys.readouterr()
    assert captured.out == "before\n"
    assert captured.err.splitlines()[0] == "runtime error: division by zero"
    assert "called from <script> (line 3)" in captured.err
    assert "Traceback" not in captured.err


def test_tree_engine_reports_the_same_error_without_a_call_chain(program, capsys):
    path = program("fn f(x) { return 1 / x; }\nprint f(0);\n")
    assert ember("run", path, "--engine", "tree") == 1
    err = capsys.readouterr().err
    assert err.splitlines()[:2] == ["runtime error: division by zero", f"  --> {path}:1:20"]


def test_step_limit(program, capsys):
    assert ember("run", program("while true { }"), "--max-steps", "1000") == 1
    assert "step limit" in capsys.readouterr().err


def test_gc_stats_go_to_stderr(program, capsys):
    path = program("for i in 0..5000 { let junk = [i]; }")
    assert ember("run", path, "--gc-stats") == 0
    err = capsys.readouterr().err
    assert err.startswith("gc: 5001 objects allocated, ") and "collections" in err


def test_gc_flags_are_refused_for_the_tree_walker(program, capsys):
    assert ember("run", program("print 1;"), "--engine", "tree", "--gc-stress") == 2
    assert "need the VM engine" in capsys.readouterr().err


def test_windows_line_endings_and_a_byte_order_mark(program, capsys):
    path = program("", raw=b"\xef\xbb\xbfprint 1;\r\nprint 2 +\r\n  nil;\r\n")
    assert ember("run", path) == 1
    captured = capsys.readouterr()
    assert captured.out == "1\n"
    assert f"  --> {path}:2:9" in captured.err and " 2 | print 2 +\n" in captured.err


def test_empty_file_is_a_valid_program(program, capsys):
    assert ember("run", program("")) == 0
    assert capsys.readouterr().out == ""


# --- files that cannot be read ---------------------------------------------------------


def test_missing_file(tmp_path, capsys):
    assert ember("run", tmp_path / "nope.ember") == 2
    err = capsys.readouterr().err
    assert err.startswith("ember: file not found: ") and err.count("\n") == 1


def test_a_folder_instead_of_a_file(tmp_path, capsys):
    assert ember("check", tmp_path) == 2
    assert "is a folder, not a file" in capsys.readouterr().err


def test_file_that_is_not_utf8(program, capsys):
    assert ember("run", program("", raw=b'print "\xff\xfe";')) == 2
    assert "is not valid UTF-8 text (byte 7)" in capsys.readouterr().err


def test_file_with_a_nul_byte_is_a_compile_error_not_a_crash(program, capsys):
    assert ember("run", program("", raw=b"print 1;\x00print 2;")) == 1
    assert "unexpected character" in capsys.readouterr().err


def test_file_that_is_too_large(program, capsys, monkeypatch):
    monkeypatch.setattr(cli, "MAX_SOURCE_BYTES", 1024)
    assert ember("run", program("print 1;\n" * 200)) == 2
    assert "is larger than" in capsys.readouterr().err


@pytest.mark.skipif(
    sys.platform == "win32", reason="chmod cannot make a file unreadable on Windows"
)
def test_file_without_read_permission(program, capsys):
    path = program("print 1;")
    path.chmod(0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("running as a user who can read anything")
        assert ember("run", path) == 2
        assert "permission denied" in capsys.readouterr().err
    finally:
        path.chmod(0o600)


def test_a_path_with_spaces_and_unicode(tmp_path, capsys):
    folder = tmp_path / "my progés"
    folder.mkdir()
    path = folder / "héllo world.ember"
    path.write_text("print 7;", encoding="utf-8")
    assert ember("run", path) == 0
    assert capsys.readouterr().out == "7\n"


# --- usage errors ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["run"],
        ["run", "x.ember", "--max-steps", "0"],
        ["run", "x.ember", "--max-steps", "-5"],
        ["run", "x.ember", "--max-steps", "many"],
        ["run", "x.ember", "--engine", "jit"],
        ["fuzz", "--programs", "0"],
        ["fuzz", "--seed", "-1"],
        ["fuzz", "--size", "0"],
        ["fuzz", "--size", "501"],
        ["fuzz", "--plant", "no-such-bug"],
        ["crashfuzz", "--inputs", "0"],
        ["crashfuzz", "--mode", "everything"],
        ["bench", "--repeat", "0"],
        ["bench", "--scale", "0"],
        ["bench", "--scale", "nan"],
        ["bench", "--scale", "1000"],
        ["gen", "--seed", "x"],
        ["frobnicate"],
    ],
)
def test_bad_arguments_exit_two_with_one_message(argv, capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(argv)
    assert info.value.code == 2
    assert "error:" in capsys.readouterr().err


def test_no_command_prints_help_and_exits_two(capsys):
    assert cli.main([]) == 2
    assert "usage: ember" in capsys.readouterr().out


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])
    assert info.value.code == 0
    assert capsys.readouterr().out.strip() == f"ember {__version__}"


def test_unknown_benchmark_name(capsys):
    assert ember("bench", "--only", "quicksort") == 2
    assert "unknown benchmark 'quicksort'" in capsys.readouterr().err


def test_ctrl_c_exits_130(program, capsys, monkeypatch):
    def interrupted(args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "cmd_check", interrupted)
    parser_default = cli.build_parser
    monkeypatch.setattr(cli, "build_parser", lambda: _with_handler(parser_default(), interrupted))
    assert ember("check", program("print 1;")) == 130
    assert "interrupted" in capsys.readouterr().err


def _with_handler(parser, handler):
    class Wrapped:
        def parse_args(self, argv):
            args = parser.parse_args(argv)
            args.handler = handler
            return args

    return Wrapped()


# --- the other commands ----------------------------------------------------------------


def test_check(program, capsys):
    assert ember("check", program("fn f() { return 1; }")) == 0
    assert capsys.readouterr().out == "ok\n"
    assert ember("check", program("print missing;")) == 1
    assert "undefined variable 'missing'" in capsys.readouterr().err


def test_dis_and_the_optimiser_flags(program, capsys):
    path = program("let i = 0;\nwhile i < 3 { i = i + 1; }\nprint 2 * 21;")
    assert ember("dis", path) == 0
    optimised = capsys.readouterr().out
    assert ember("dis", path, "--no-fold", "--no-peephole", "--no-super") == 0
    plain = capsys.readouterr().out
    assert "ADD_CONST" in optimised and "[super]" in optimised and "; 42" in optimised
    assert "ADD_CONST" not in plain and "MUL" in plain
    assert ember("dis", program("print (;")) == 1


def test_profile_counts_instructions(program, capsys):
    path = program("let t = 0; for i in 0..10 { t = t + i; } print t;")
    assert ember("profile", path, "--json") == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out[captured.out.index("{") :])
    assert captured.out.startswith("45\n")
    assert data["total"] == sum(data["by_opcode"].values()) > 50
    assert ember("profile", path) == 0
    assert "instructions executed" in capsys.readouterr().err


def test_gen_prints_a_program_that_runs(tmp_path, capsys):
    assert ember("gen", "--seed", "11", "--size", "15") == 0
    source = capsys.readouterr().out
    path = tmp_path / "generated.ember"
    path.write_text(source, encoding="utf-8")
    assert ember("check", path) == 0


def test_fuzz_clean_run(capsys):
    assert ember("fuzz", "--programs", "12", "--seed", "40") == 0
    out = capsys.readouterr().out
    assert "programs generated:        12 (seeds 40..51)" in out
    assert "total runs compared:       96" in out
    assert "programs with a mismatch:  0" in out


def test_fuzz_with_a_planted_bug_fails_and_prints_a_small_program(capsys):
    assert ember("fuzz", "--programs", "200", "--plant", "fold-sub-swap") == 1
    out = capsys.readouterr().out
    assert "MISMATCH at seed" in out and "planted bug:               fold-sub-swap" in out
    reduced = out.split("still shows the mismatch:\n\n")[1]
    assert "-" in reduced and 1 <= len(reduced.splitlines()) <= 25


def test_fuzz_json(capsys):
    assert ember("fuzz", "--programs", "5", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["programs"] == 5 and data["runs"] == 40 and data["mismatching_programs"] == 0
    assert (
        ember("fuzz", "--programs", "50", "--json", "--plant", "break-no-pop", "--no-reduce") == 1
    )
    data = json.loads(capsys.readouterr().out)
    assert data["planted_bug"] == "break-no-pop" and data["failing_seeds"]
    assert "reduced_program" not in data


def test_crashfuzz(capsys):
    assert ember("crashfuzz", "--inputs", "40") == 0
    out = capsys.readouterr().out
    assert [line.split()[0] for line in out.splitlines()[1:5]] == [
        "bytes",
        "tokens",
        "mutate",
        "deep",
    ]
    assert ember("crashfuzz", "--inputs", "20", "--mode", "deep", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["modes"]["deep"]["inputs"] == 20 and data["modes"]["deep"]["front_end_crashes"] == 0


def test_bench_small(capsys):
    assert (
        ember("bench", "--only", "fib", "--only", "strings", "--repeat", "1", "--scale", "0.05")
        == 0
    )
    out = capsys.readouterr().out
    assert "fib" in out and "strings" in out and "x slower" in out
    assert ember("bench", "--only", "fib", "--repeat", "1", "--scale", "0.3", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["results"][0]["instructions_executed"]["vm_all"] > 0


def test_the_installed_module_runs_as_a_subprocess(program):
    path = program('print "café \U0001f525";\nprint 1 / 0;\n')
    done = subprocess.run(  # noqa: S603 - our own interpreter and module
        [sys.executable, "-m", "emberlang", "run", str(path)], capture_output=True, timeout=60
    )
    assert done.returncode == 1
    assert done.stdout.decode("utf-8").splitlines() == ["café \U0001f525"]
    assert b"runtime error: division by zero" in done.stderr and b"Traceback" not in done.stderr
