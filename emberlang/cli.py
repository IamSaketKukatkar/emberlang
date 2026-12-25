"""Command line interface: ``ember <command> ...``.

Exit codes
    0    success
    1    the program failed (compile error, runtime error, step limit), or a
         fuzzer found a mismatch or a crash
    2    usage error: bad flag, bad value, file missing or unreadable
    3    internal error (a bug in ember itself)
    130  interrupted with Ctrl-C
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, faults
from .errors import CompileError, EmberError, InternalError
from .runner import Options, Session, compile_source

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_INTERNAL, EXIT_INTERRUPTED = 0, 1, 2, 3, 130

#: Refuse source files bigger than this; nothing sensible is that large.
MAX_SOURCE_BYTES = 8 * 1024 * 1024


class UsageError(Exception):
    """A problem with how the tool was called. Printed as one line; exit code 2."""


def _positive(name: str, minimum: int = 1, maximum: int | None = None):
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{name} must be a whole number") from None
        if value < minimum or (maximum is not None and value > maximum):
            limit = (
                f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
            )
            raise argparse.ArgumentTypeError(f"{name} must be {limit}")
        return value

    return parse


def _scale(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("--scale must be a number") from None
    if not 0.01 <= value <= 20:
        raise argparse.ArgumentTypeError("--scale must be between 0.01 and 20")
    return value


def read_source(path: str) -> str:
    """Read a program from a file, or from standard input when ``path`` is ``-``."""
    if path == "-":
        data = sys.stdin.buffer.read(MAX_SOURCE_BYTES + 1)
    else:
        if os.path.isdir(path):  # checked first: opening a folder fails differently per OS
            raise UsageError(f"{path} is a folder, not a file")
        try:
            with open(path, "rb") as handle:
                data = handle.read(MAX_SOURCE_BYTES + 1)
        except FileNotFoundError:
            raise UsageError(f"file not found: {path}") from None
        except PermissionError:
            raise UsageError(f"permission denied: {path}") from None
        except OSError as err:
            raise UsageError(f"cannot read {path}: {err.strerror or err}") from None
    if len(data) > MAX_SOURCE_BYTES:
        raise UsageError(f"{path} is larger than {MAX_SOURCE_BYTES // (1024 * 1024)} MB")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise UsageError(f"{path} is not valid UTF-8 text (byte {err.start})") from None


def _options(args: argparse.Namespace) -> Options:
    return Options(
        engine=getattr(args, "engine", "vm"),
        fold=not args.no_fold,
        peephole=not args.no_peephole,
        superinstructions=not args.no_super,
        gc_stress=getattr(args, "gc_stress", False),
        max_steps=getattr(args, "max_steps", None),
    )


def _report(err: EmberError, source: str, filename: str) -> int:
    from .repl import report

    print(report(err, source, filename), file=sys.stderr)
    return EXIT_INTERNAL if isinstance(err, InternalError) else EXIT_FAILED


# --- commands ----------------------------------------------------------------------


def cmd_run(args: argparse.Namespace) -> int:
    source = read_source(args.file)
    options = _options(args)
    if options.engine == "tree" and (args.gc_stress or args.gc_stats):
        raise UsageError(
            "--gc-stress and --gc-stats need the VM engine (the tree-walker has no heap)"
        )
    session = Session(options)
    name = "<stdin>" if args.file == "-" else args.file
    code = EXIT_OK
    try:
        session.run(source)
    except EmberError as err:
        sys.stdout.flush()
        code = _report(err, source, name)
    if args.gc_stats:
        stats = session.vm.heap.stats()
        print(
            f"gc: {stats['allocated']} objects allocated, {stats['freed']} freed, "
            f"{stats['live']} live at exit, peak {stats['peak_live']}, "
            f"{stats['collections']} collections",
            file=sys.stderr,
        )
    return code


def cmd_check(args: argparse.Namespace) -> int:
    source = read_source(args.file)
    try:
        compile_source(source)
    except CompileError as err:
        return _report(err, source, "<stdin>" if args.file == "-" else args.file)
    print("ok")
    return EXIT_OK


def cmd_dis(args: argparse.Namespace) -> int:
    from .disasm import disassemble
    from .resolver import GlobalTable

    source = read_source(args.file)
    table = GlobalTable()
    try:
        proto = compile_source(source, _options(args), table)
    except CompileError as err:
        return _report(err, source, "<stdin>" if args.file == "-" else args.file)
    print(disassemble(proto, table.names))
    return EXIT_OK


def cmd_profile(args: argparse.Namespace) -> int:
    from .profile import count_instructions

    source = read_source(args.file)
    try:
        counts = count_instructions(source, _options(args), sys.stdout.write)
    except EmberError as err:
        sys.stdout.flush()
        return _report(err, source, "<stdin>" if args.file == "-" else args.file)
    total = sum(counts.values())
    if args.json:
        print(json.dumps({"total": total, "by_opcode": counts}, indent=2))
        return EXIT_OK
    print(f"{total:,} instructions executed", file=sys.stderr)
    for name, count in sorted(counts.items(), key=lambda item: -item[1]):
        print(f"  {name:<22}{count:>14,}  {100 * count / total:5.1f}%", file=sys.stderr)
    return EXIT_OK


def cmd_repl(args: argparse.Namespace) -> int:
    from .repl import repl

    return repl(Session(_options(args)))


def cmd_gen(args: argparse.Namespace) -> int:
    from .generator import generate

    sys.stdout.write(generate(args.seed, args.size))
    return EXIT_OK


def cmd_fuzz(args: argparse.Namespace) -> int:
    from . import difftest
    from .reducer import reduce_source

    started = time.perf_counter()
    if args.plant:
        with faults.planted(args.plant):
            report = difftest.fuzz(args.seed, args.programs, args.size, args.max_steps, True)
            reduced = _reduce(report, args, difftest, reduce_source)
    else:
        report = difftest.fuzz(args.seed, args.programs, args.size, args.max_steps)
        reduced = _reduce(report, args, difftest, reduce_source)
    elapsed = time.perf_counter() - started

    if args.json:
        data = report.to_json()
        data.update(first_seed=args.seed, planted_bug=args.plant, seconds=round(elapsed, 1))
        if reduced is not None:
            data["reduced_program"] = reduced
        print(json.dumps(data, indent=2))
        return EXIT_FAILED if report.failures else EXIT_OK

    last = args.seed + report.programs - 1
    print(f"programs generated:        {report.programs} (seeds {args.seed}..{last})")
    if args.plant:
        print(f"planted bug:               {args.plant} ({faults.FAULTS[args.plant]})")
    print(f"configurations per program: {len(difftest.CONFIGS)}")
    print(f"total runs compared:       {report.runs}")
    print(f"output lines compared:     {report.output_lines}")
    outcomes = ", ".join(f"{name} {count}" for name, count in sorted(report.statuses.items()))
    print(f"how the programs ended:    {outcomes}")
    print(f"programs with a mismatch:  {len(report.failures)}")
    print(f"time:                      {elapsed:.1f} s")
    for seed, _, mismatches in report.failures[:5]:
        print(f"\nMISMATCH at seed {seed} ({len(mismatches)} configurations disagree); first:")
        print(mismatches[0].describe())
    if reduced is not None:
        print("\nsmallest program found that still shows the mismatch:\n")
        print(reduced, end="")
    return EXIT_FAILED if report.failures else EXIT_OK


def _reduce(report, args, difftest, reduce_source) -> str | None:
    """Shrink the first failing program (while any planted bug is still switched on)."""
    if not report.failures or args.no_reduce:
        return None
    _, source, _ = report.failures[0]
    return reduce_source(source, lambda text: bool(difftest.check(text, args.max_steps)[1]))


def cmd_crashfuzz(args: argparse.Namespace) -> int:
    from . import crashfuzz

    modes = crashfuzz.MODES if args.mode == "all" else (args.mode,)
    started = time.perf_counter()
    reports = {mode: crashfuzz.crash_fuzz(mode, args.seed, args.inputs) for mode in modes}
    elapsed = time.perf_counter() - started
    bad = sum(len(r.crashes) + len(r.mismatches) for r in reports.values())
    if args.json:
        data = {mode: r.to_json() for mode, r in reports.items()}
        print(json.dumps({"modes": data, "seconds": round(elapsed, 1)}, indent=2))
        return EXIT_FAILED if bad else EXIT_OK
    print(
        f"{'mode':<8}{'inputs':>9}{'rejected':>10}{'compiled':>10}{'crashes':>9}{'mismatches':>12}"
    )
    for mode, r in reports.items():
        print(
            f"{mode:<8}{r.inputs:>9}{r.rejected:>10}{r.compiled:>10}"
            f"{len(r.crashes):>9}{len(r.mismatches):>12}"
        )
    print(f"time: {elapsed:.1f} s")
    print("rejected = clean compile error; crashes = any other exception from the front end;")
    print("mismatches = compiled, but the tree-walker and the VM disagreed")
    for mode, r in reports.items():
        for _, seed, detail in r.crashes[:3]:
            print(f"CRASH    mode={mode} seed={seed}: {detail}")
        for _, seed, expected, actual in r.mismatches[:3]:
            print(f"MISMATCH mode={mode} seed={seed}: {expected.brief()} | {actual.brief()}")
    return EXIT_FAILED if bad else EXIT_OK


def cmd_bench(args: argparse.Namespace) -> int:
    from . import bench

    names = args.only or list(bench.BENCHMARKS)
    unknown = [name for name in names if name not in bench.BENCHMARKS]
    if unknown:
        known = ", ".join(bench.BENCHMARKS)
        raise UsageError(f"unknown benchmark {unknown[0]!r} (choose from: {known})")
    results = []
    for name in names:
        if not args.json:
            print(f"running {name} ...", file=sys.stderr)
        results.append(bench.run_benchmark(name, args.repeat, args.scale))
    if args.json:
        print(
            json.dumps({"repeat": args.repeat, "results": [r.to_json() for r in results]}, indent=2)
        )
    else:
        print(bench.format_table(results))
    return EXIT_OK


# --- argument parsing ----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ember",
        description="Ember: a small language with a bytecode VM, checked against a "
        "reference interpreter by differential fuzzing.",
    )
    parser.add_argument("--version", action="version", version=f"ember {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")

    def add_optimiser_flags(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--no-fold", action="store_true", help="switch constant folding off")
        sub.add_argument("--no-peephole", action="store_true", help="switch the peephole pass off")
        sub.add_argument("--no-super", action="store_true", help="switch superinstructions off")

    def add_engine_flags(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--engine", choices=("vm", "tree"), default="vm", help="vm (default) or tree"
        )
        add_optimiser_flags(sub)
        sub.add_argument("--gc-stress", action="store_true", help="collect before every allocation")
        sub.add_argument(
            "--max-steps",
            type=_positive("--max-steps"),
            metavar="N",
            help="stop after N loop turns plus calls",
        )

    run = commands.add_parser("run", help="run a program")
    run.add_argument("file", help="source file, or - for standard input")
    add_engine_flags(run)
    run.add_argument("--gc-stats", action="store_true", help="print collector statistics at exit")
    run.set_defaults(handler=cmd_run)

    check = commands.add_parser("check", help="compile a program without running it")
    check.add_argument("file")
    check.set_defaults(handler=cmd_check, no_fold=False, no_peephole=False, no_super=False)

    dis = commands.add_parser("dis", help="show the bytecode a program compiles to")
    dis.add_argument("file")
    add_optimiser_flags(dis)
    dis.set_defaults(handler=cmd_dis)

    profile = commands.add_parser("profile", help="run a program and count instructions executed")
    profile.add_argument("file")
    add_optimiser_flags(profile)
    profile.add_argument("--json", action="store_true")
    profile.set_defaults(handler=cmd_profile)

    repl = commands.add_parser("repl", help="interactive prompt")
    add_engine_flags(repl)
    repl.set_defaults(handler=cmd_repl)

    gen = commands.add_parser("gen", help="print one random program")
    gen.add_argument("--seed", type=_positive("--seed", 0), default=0)
    gen.add_argument("--size", type=_positive("--size", 1, 500), default=40)
    gen.set_defaults(handler=cmd_gen)

    fuzz = commands.add_parser("fuzz", help="differential fuzzing: random programs, every engine")
    fuzz.add_argument("--seed", type=_positive("--seed", 0), default=0, help="first seed")
    fuzz.add_argument("--programs", type=_positive("--programs"), default=500)
    fuzz.add_argument("--size", type=_positive("--size", 1, 500), default=40, help="statements")
    fuzz.add_argument("--max-steps", type=_positive("--max-steps"), default=20_000)
    fuzz.add_argument("--plant", choices=sorted(faults.FAULTS), help="switch a deliberate bug on")
    fuzz.add_argument("--no-reduce", action="store_true", help="do not shrink a failing program")
    fuzz.add_argument("--json", action="store_true")
    fuzz.set_defaults(handler=cmd_fuzz)

    crash = commands.add_parser("crashfuzz", help="feed the front end garbage; it must not crash")
    crash.add_argument(
        "--mode", choices=("bytes", "tokens", "mutate", "deep", "all"), default="all"
    )
    crash.add_argument("--seed", type=_positive("--seed", 0), default=0)
    crash.add_argument("--inputs", type=_positive("--inputs"), default=2000, help="inputs per mode")
    crash.add_argument("--json", action="store_true")
    crash.set_defaults(handler=cmd_crashfuzz)

    bench = commands.add_parser("bench", help="run the benchmark programs")
    bench.add_argument(
        "--only", action="append", metavar="NAME", help="may be given more than once"
    )
    bench.add_argument("--repeat", type=_positive("--repeat", 1, 100), default=3)
    bench.add_argument("--scale", type=_scale, default=1.0, help="multiply the problem sizes")
    bench.add_argument("--json", action="store_true")
    bench.set_defaults(handler=cmd_bench)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)  # argparse exits with code 2 on a bad flag or value
    if args.command is None:
        parser.print_help()
        return EXIT_USAGE
    for stream in (sys.stdout, sys.stderr):
        try:  # so emoji print on a Windows console too
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    try:
        code = args.handler(args)
        sys.stdout.flush()
        return code
    except UsageError as err:
        print(f"ember: {err}", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("ember: interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
    except BrokenPipeError:
        # The reader of our output went away (for example `ember run x | head`).
        try:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
        except OSError:
            pass
        return EXIT_OK
