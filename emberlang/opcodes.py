"""The instruction set of the virtual machine.

Bytecode is a flat list of integers: an opcode followed by its operands.

The numbers are not arbitrary. They are ordered by how often each instruction
ran in a profile of the benchmark programs, most frequent first, and the VM
finds an instruction's code with a tree of ``<`` comparisons on the number
(see the dispatch loop in ``vm.py``). The four most common instructions are
reached in three comparisons; rare ones take longer. If you renumber anything
here, the comparisons in ``vm.py`` must be changed to match, and
``tests/test_vm.py`` has a test that fails if the two drift apart.

Instructions in ``SUPER`` are superinstructions: one instruction that does
the work of a common pair or triple. The compiler never emits them directly;
the optimiser fuses them in, and only when that optimisation is switched on.
"""

from __future__ import annotations

GET_LOCAL = 0
GET_LOCAL2 = 1
ADD = 2
GET_GLOBAL = 3
RETURN = 4
CALL = 5
INVOKE = 6
SUPER_INVOKE = 7
GET_LOCAL_CONST = 8
SUB_CONST = 9
SET_LOCAL_POP = 10
MUL = 11
JUMP_IF_NOT_LT = 12
POP = 13
GET_LOCAL_FIELD = 14
SET_FIELD = 15
ADD_CONST = 16
LOOP = 17
CONST = 18
GET_INDEX = 19
JUMP_IF_NOT_EQ = 20
GET_FIELD = 21
SET_FIELD_POP = 22
INC_LOCAL = 23
JUMP_IF_NOT_LT_LOCALS = 24
POP_JUMP_IF_FALSE = 25
SUB = 26
SET_LOCAL = 27
NIL = 28
DIV = 29
JUMP = 30
LT = 31
JUMP_IF_NOT_GE = 32
JUMP_IF_NOT_GT = 33
JUMP_IF_NOT_LE = 34
DEC_LOCAL = 35
GET_UPVALUE = 36
SET_UPVALUE = 37
SET_INDEX = 38
POPN = 39
EQ = 40
TRUE = 41
FALSE = 42
NOT = 43
MOD = 44
NE = 45
LE = 46
GT = 47
GE = 48
NEG = 49
POP_JUMP_IF_TRUE = 50
JUMP_IF_FALSE_OR_POP = 51
JUMP_IF_TRUE_OR_POP = 52
SET_GLOBAL = 53
DEFINE_GLOBAL = 54
BIND_CALLEE = 55
CLOSURE = 56
CLOSE_UPVALUE = 57
CLASS = 58
INHERIT = 59
METHOD = 60
BUILD_LIST = 61
PRINT = 62
RANGE_CHECK = 63

#: Opcode number -> name.
NAMES = (
    "GET_LOCAL",
    "GET_LOCAL2",
    "ADD",
    "GET_GLOBAL",
    "RETURN",
    "CALL",
    "INVOKE",
    "SUPER_INVOKE",
    "GET_LOCAL_CONST",
    "SUB_CONST",
    "SET_LOCAL_POP",
    "MUL",
    "JUMP_IF_NOT_LT",
    "POP",
    "GET_LOCAL_FIELD",
    "SET_FIELD",
    "ADD_CONST",
    "LOOP",
    "CONST",
    "GET_INDEX",
    "JUMP_IF_NOT_EQ",
    "GET_FIELD",
    "SET_FIELD_POP",
    "INC_LOCAL",
    "JUMP_IF_NOT_LT_LOCALS",
    "POP_JUMP_IF_FALSE",
    "SUB",
    "SET_LOCAL",
    "NIL",
    "DIV",
    "JUMP",
    "LT",
    "JUMP_IF_NOT_GE",
    "JUMP_IF_NOT_GT",
    "JUMP_IF_NOT_LE",
    "DEC_LOCAL",
    "GET_UPVALUE",
    "SET_UPVALUE",
    "SET_INDEX",
    "POPN",
    "EQ",
    "TRUE",
    "FALSE",
    "NOT",
    "MOD",
    "NE",
    "LE",
    "GT",
    "GE",
    "NEG",
    "POP_JUMP_IF_TRUE",
    "JUMP_IF_FALSE_OR_POP",
    "JUMP_IF_TRUE_OR_POP",
    "SET_GLOBAL",
    "DEFINE_GLOBAL",
    "BIND_CALLEE",
    "CLOSURE",
    "CLOSE_UPVALUE",
    "CLASS",
    "INHERIT",
    "METHOD",
    "BUILD_LIST",
    "PRINT",
    "RANGE_CHECK",
)

#: Opcode number -> how many operand words follow it.
OPERANDS = (
    1,
    2,
    0,
    1,
    0,
    1,
    2,
    2,
    2,
    1,
    1,
    0,
    1,
    0,
    2,
    1,
    1,
    1,
    1,
    0,
    1,
    1,
    1,
    2,
    3,
    1,
    0,
    1,
    0,
    0,
    1,
    0,
    1,
    1,
    1,
    2,
    1,
    1,
    0,
    1,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    1,
    1,
    1,
    1,
    1,
    2,
    1,
    0,
    1,
    0,
    1,
    1,
    0,
    0,
)

#: Instructions whose first operand is a jump target.
JUMPS = frozenset(
    {
        JUMP,
        LOOP,
        POP_JUMP_IF_FALSE,
        POP_JUMP_IF_TRUE,
        JUMP_IF_FALSE_OR_POP,
        JUMP_IF_TRUE_OR_POP,
        JUMP_IF_NOT_LT,
        JUMP_IF_NOT_LE,
        JUMP_IF_NOT_GT,
        JUMP_IF_NOT_GE,
        JUMP_IF_NOT_EQ,
        JUMP_IF_NOT_LT_LOCALS,
    }
)

#: Superinstructions and the sequence each one replaces.
SUPER = {
    GET_LOCAL2: "GET_LOCAL a; GET_LOCAL b",
    GET_LOCAL_CONST: "GET_LOCAL a; CONST k",
    ADD_CONST: "CONST k; ADD",
    SUB_CONST: "CONST k; SUB",
    JUMP_IF_NOT_LT: "LT; POP_JUMP_IF_FALSE",
    JUMP_IF_NOT_LE: "LE; POP_JUMP_IF_FALSE",
    JUMP_IF_NOT_GT: "GT; POP_JUMP_IF_FALSE",
    JUMP_IF_NOT_GE: "GE; POP_JUMP_IF_FALSE",
    JUMP_IF_NOT_EQ: "EQ; POP_JUMP_IF_FALSE",
    JUMP_IF_NOT_LT_LOCALS: "GET_LOCAL a; GET_LOCAL b; LT; POP_JUMP_IF_FALSE",
    SET_LOCAL_POP: "SET_LOCAL a; POP",
    SET_FIELD_POP: "SET_FIELD k; POP",
    INC_LOCAL: "GET_LOCAL a; CONST k; ADD; SET_LOCAL a; POP",
    DEC_LOCAL: "GET_LOCAL a; CONST k; SUB; SET_LOCAL a; POP",
    GET_LOCAL_FIELD: "GET_LOCAL a; GET_FIELD k",
    INVOKE: "BIND_CALLEE k n; CALL n",
    POPN: "POP; POP; ...",
}
