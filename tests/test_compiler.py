"""The compiler, the three optimisations and the disassembler."""

import pytest

from emberlang import opcodes as op
from emberlang.bytecode import FunctionProto, Instr
from emberlang.disasm import disassemble
from emberlang.optimizer import fuse, peephole
from emberlang.runner import Options, compile_source

from .helpers import out

NONE = Options(fold=False, peephole=False, superinstructions=False)
FOLD = Options(peephole=False, superinstructions=False)
PEEP = Options(fold=False, superinstructions=False)
SUPER = Options(fold=False, peephole=False)


def ops(proto: FunctionProto) -> list[str]:
    names, ip = [], 0
    while ip < len(proto.code):
        names.append(op.NAMES[proto.code[ip]])
        ip += 1 + op.OPERANDS[proto.code[ip]]
    return names


def all_ops(proto: FunctionProto) -> list[str]:
    names = ops(proto)
    for constant in proto.constants:
        if isinstance(constant, FunctionProto):
            names += all_ops(constant)
    return names


def compiled(source: str, options: Options = NONE) -> FunctionProto:
    return compile_source(source, options)


# --- the plain compiler ------------------------------------------------------------


def test_expression_compiles_to_postfix_order():
    assert ops(compiled("print 1 + 2 * 3;")) == [
        "CONST",
        "CONST",
        "CONST",
        "MUL",
        "ADD",
        "PRINT",
        "NIL",
        "RETURN",
    ]


def test_locals_use_stack_slots_and_globals_use_global_slots():
    proto = compiled("let g = 1; { let a = 2; let b = a; print b + g; }")
    assert ops(proto) == [
        "CONST", "DEFINE_GLOBAL",
        "CONST", "GET_LOCAL", "GET_LOCAL", "GET_GLOBAL", "ADD", "PRINT", "POP", "POP",
        "NIL", "RETURN",
    ]  # fmt: skip
    assert proto.code[6:8] == [op.GET_LOCAL, 1]  # 'a' is slot 1; slot 0 is the script itself


def test_constants_are_shared_but_never_confused():
    proto = compiled(
        'print 1; print 1; print 1.0; print "1"; print true; print 0.0; print -0.0;', FOLD
    )
    assert proto.constants == [1, 1.0, "1", 0.0, -0.0]
    assert [repr(c) for c in proto.constants] == ["1", "1.0", "'1'", "0.0", "-0.0"]


def test_captured_variables_are_closed_not_popped():
    proto = compiled("{ let a = 1; let b = 2; fn f() { return a; } }")
    assert ops(proto)[-5:] == ["POP", "POP", "CLOSE_UPVALUE", "NIL", "RETURN"]
    inner = next(c for c in proto.constants if isinstance(c, FunctionProto))
    assert inner.upvalues == [(True, 1)]
    assert ops(inner) == ["GET_UPVALUE", "RETURN", "NIL", "RETURN"]


def test_upvalues_chain_through_enclosing_functions():
    proto = compiled("fn a() { let x = 1; fn b() { fn c() { return x; } } }")
    a = next(c for c in proto.constants if isinstance(c, FunctionProto))
    b = next(c for c in a.constants if isinstance(c, FunctionProto))
    c = next(c for c in b.constants if isinstance(c, FunctionProto))
    assert b.upvalues == [(True, 1)] and c.upvalues == [(False, 0)]


def test_every_code_word_has_a_source_position():
    proto = compiled("let a = 1;\nwhile a < 3 {\n  a = a + 1;\n}\nprint a;", Options())
    assert len(proto.positions) == len(proto.code)
    assert {line for line, _ in proto.positions} == {1, 2, 3, 5}


def test_jump_operands_land_on_instruction_starts():
    source = "let i = 0; while i < 9 { if i % 2 == 0 { i = i + 1; continue; } if i > 6 { break; } i = i + 2; }"
    for options in (NONE, PEEP, SUPER, Options()):
        proto = compiled(source, options)
        starts, ip = set(), 0
        while ip < len(proto.code):
            starts.add(ip)
            ip += 1 + op.OPERANDS[proto.code[ip]]
        for ip in starts:
            if proto.code[ip] in op.JUMPS:
                assert proto.code[ip + 1] in starts


# --- constant folding ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "constant"),
    [
        ("2 * 60 * 60", 7200),
        ("(1 + 2) * (3 + 4)", 21),
        ("7 / 2", 3.5),
        ("7 % 3", 1),
        ("-(3)", -3),
        ('"a" + "b" + "c"', "abc"),
        ("1.5 + 1", 2.5),
        ("-0.0", -0.0),
    ],
)
def test_constant_expressions_are_folded(expression, constant):
    proto = compiled(f"print {expression};", FOLD)
    assert ops(proto) == ["CONST", "PRINT", "NIL", "RETURN"]
    assert repr(proto.constants[0]) == repr(constant)


def test_folding_booleans_and_short_circuits():
    assert ops(compiled("print 1 < 2;", FOLD))[0] == "TRUE"
    assert ops(compiled("print !nil;", FOLD))[0] == "TRUE"
    assert ops(compiled("print 1 == 1.0 and 2 != 2;", FOLD))[0] == "FALSE"
    assert ops(compiled("let x = 1; print true and x;", FOLD))[2:4] == ["GET_GLOBAL", "PRINT"]
    assert ops(compiled("let x = 1; print false and x;", FOLD))[2:4] == ["FALSE", "PRINT"]
    assert ops(compiled("let x = 1; print nil or x;", FOLD))[2:4] == ["GET_GLOBAL", "PRINT"]


@pytest.mark.parametrize("expression", ["1 / 0", "5 % 0", '1 + "a"', "-true", '"a" < 1', "nil * 2"])
def test_expressions_that_would_fail_are_not_folded(expression):
    assert ops(compiled(f"print {expression};", FOLD)) == ops(
        compiled(f"print {expression};", NONE)
    )


def test_folding_does_not_build_huge_constants():
    proto = compiled('let s = "' + "x" * 3000 + '" + "' + "y" * 3000 + '";', FOLD)
    assert "ADD" in ops(proto)


def test_folding_reaches_inside_functions_classes_and_lists():
    source = "fn f() { return [1 + 1, 2 * 2]; } class A { m() { return fn() { return 3 + 3; }; } }"
    assert "ADD" not in all_ops(compiled(source, FOLD)) and "MUL" not in all_ops(
        compiled(source, FOLD)
    )
    assert all_ops(compiled(source, NONE)).count("ADD") == 2


def test_folding_off_leaves_arithmetic_alone():
    assert ops(compiled("print 1 + 2;", NONE)) == [
        "CONST",
        "CONST",
        "ADD",
        "PRINT",
        "NIL",
        "RETURN",
    ]


# --- peephole --------------------------------------------------------------------------


def test_peephole_removes_values_that_are_pushed_and_dropped():
    assert ops(compiled("1; nil; true;", PEEP)) == ["NIL", "RETURN"]
    # 'a;' goes first; that leaves 'push 1, pop' for the unused local, which goes too.
    assert ops(compiled("{ let a = 1; a; }", PEEP)) == ["NIL", "RETURN"]
    assert ops(compiled("{ let a = 1; a; print a; }", PEEP)) == [
        "CONST", "GET_LOCAL", "PRINT", "POP", "NIL", "RETURN",
    ]  # fmt: skip
    # Reading a global can fail (used before defined), so it must stay.
    assert ops(compiled("let g = 1; g;", PEEP)) == [
        "CONST",
        "DEFINE_GLOBAL",
        "GET_GLOBAL",
        "POP",
        "NIL",
        "RETURN",
    ]


def test_peephole_flips_a_jump_instead_of_computing_not():
    before = ops(compiled("let a = 1; if !a { print 1; }", NONE))
    after = ops(compiled("let a = 1; if !a { print 1; }", PEEP))
    assert "NOT" in before and "POP_JUMP_IF_FALSE" in before
    assert "NOT" not in after and "POP_JUMP_IF_TRUE" in after


def test_peephole_removes_a_constant_loop_test_and_dead_code():
    assert ops(compiled("while true { break; }", NONE)) == [
        "TRUE", "POP_JUMP_IF_FALSE", "JUMP", "LOOP", "NIL", "RETURN",
    ]  # fmt: skip
    assert ops(compiled("while true { break; }", PEEP)) == ["NIL", "RETURN"]
    assert ops(compiled("fn f() { return 1; print 2; }", PEEP).constants[0]) == ["CONST", "RETURN"]
    assert ops(compiled("while false { print 1; }", PEEP)) == ["NIL", "RETURN"]


def test_peephole_threads_jumps_to_jumps():
    source = "let a = 1; while a < 5 { if a == 3 { break; } else { a = a + 1; } }"
    proto = compiled(source, PEEP)
    ip = 0
    while ip < len(proto.code):
        if proto.code[ip] in op.JUMPS and proto.code[ip] != op.LOOP:
            assert proto.code[proto.code[ip + 1]] != op.JUMP
        ip += 1 + op.OPERANDS[proto.code[ip]]
    assert out(source + " print a;") == ["3"]


def test_peephole_never_rewrites_across_a_jump_target():
    # CONST; POP is removable, but not when something jumps to the POP.
    pos = (1, 1)
    instrs = [
        Instr(op.TRUE, [], pos),
        Instr(op.JUMP_IF_TRUE_OR_POP, [3], pos),
        Instr(op.CONST, [0], pos),
        Instr(op.POP, [], pos),
        Instr(op.NIL, [], pos),
        Instr(op.RETURN, [], pos),
    ]
    assert [op.NAMES[i.op] for i in peephole(instrs)] == [
        "TRUE", "JUMP_IF_TRUE_OR_POP", "CONST", "POP", "NIL", "RETURN",
    ]  # fmt: skip


def test_peephole_off_changes_nothing():
    assert "NOT" in ops(compiled("let a = 1; if !a { }", SUPER))


# --- superinstructions -----------------------------------------------------------------


def test_superinstructions_only_appear_when_switched_on():
    source = """
    class P { init() { this.x = 1; } get() { return this.x; } }
    fn f(a, b) { let c = a + 1; c = c - 1; if a * 2 < b { return a + b; } while c <= 3 { c = c + 1; }
                 for i in 0..3 { c = c + i; } return P().get() + c - 2; }
    print f(1, 2);
    """
    supers = {op.NAMES[number] for number in op.SUPER}
    for options in (NONE, FOLD, PEEP):
        assert not supers & set(all_ops(compiled(source, options)))
    used = supers & set(all_ops(compiled(source, SUPER)))
    assert used >= {
        "GET_LOCAL2", "ADD_CONST", "SUB_CONST", "SET_LOCAL_POP", "JUMP_IF_NOT_LT", "JUMP_IF_NOT_LE",
        "JUMP_IF_NOT_LT_LOCALS", "INC_LOCAL", "INVOKE", "GET_LOCAL_FIELD", "SET_FIELD_POP", "POPN",
    }  # fmt: skip
    assert out(source) == ["6"]


def test_method_call_is_one_invoke_or_bind_plus_call():
    source = "class A { m() {} } let a = A(); a.m();"
    assert ops(compiled(source, NONE))[-5:] == ["BIND_CALLEE", "CALL", "POP", "NIL", "RETURN"]
    assert ops(compiled(source, SUPER))[-4:] == ["INVOKE", "POP", "NIL", "RETURN"]


def test_for_loop_overhead_shrinks_from_twelve_instructions_to_five():
    source = "fn f() { for i in 0..10 { } }"
    plain = ops(compiled(source, NONE).constants[0])
    fused = ops(compiled(source, SUPER).constants[0])
    loop_body = ["GET_LOCAL", "GET_LOCAL", "LT", "POP_JUMP_IF_FALSE", "GET_LOCAL", "POP",
                 "GET_LOCAL", "CONST", "ADD", "SET_LOCAL", "POP", "LOOP"]  # fmt: skip
    assert plain[3:15] == loop_body
    assert fused[3:8] == ["JUMP_IF_NOT_LT_LOCALS", "GET_LOCAL", "POP", "INC_LOCAL", "LOOP"]


def test_fusing_never_swallows_a_jump_target():
    pos = (1, 1)
    instrs = [
        Instr(op.POP_JUMP_IF_FALSE, [2], pos),
        Instr(op.GET_LOCAL, [1], pos),
        Instr(op.GET_LOCAL, [2], pos),  # a jump lands here: must stay separate
        Instr(op.ADD, [], pos),
        Instr(op.RETURN, [], pos),
    ]
    assert [op.NAMES[i.op] for i in fuse(instrs)] == [
        "POP_JUMP_IF_FALSE", "GET_LOCAL", "GET_LOCAL", "ADD", "RETURN",
    ]  # fmt: skip


def test_the_opcode_tables_are_consistent():
    assert len(op.NAMES) == len(op.OPERANDS) == len(set(op.NAMES))
    for number, name in enumerate(op.NAMES):
        assert getattr(op, name) == number


# --- disassembler -----------------------------------------------------------------------


def test_disassembly_lists_offsets_lines_names_and_nested_functions():
    listing = disassemble(
        compile_source('fn greet(name) {\n  return name + "!";\n}\nprint greet("x");')
    )
    lines = listing.splitlines()
    assert lines[0] == "== <script> =="
    assert lines[1].split() == ["0000", "1", "CLOSURE", "0", ";", "<fn", "greet>"]
    assert "== greet (function, 1 parameters) ==" in lines
    assert any("RETURN" in line for line in lines)
    assert any("[super]" in line for line in lines)


def test_disassembly_shows_jump_targets_globals_and_captures():
    from emberlang.resolver import GlobalTable

    table = GlobalTable()
    source = (
        "let n = 0; while n < 2 { n = n + 1; } fn f() { let a = 1; return fn() { return a; }; }"
    )
    listing = disassemble(compile_source(source, Options(), table), table.names)
    assert "; n" in listing and "-> 00" in listing
    assert "captures: local slot 1" in listing


def test_disassembly_of_odd_constants_is_printable():
    listing = disassemble(compile_source('print "a\\nb\\u{1F525}\\0" + "' + "z" * 100 + '";', NONE))
    assert "\n" not in listing.splitlines()[1] and "\0" not in listing
    assert "..." in listing
