"""Constant folding: work out ``2 * 60 * 60`` at compile time.

The pass rebuilds the tree bottom-up. Where an operator has literal operands
it asks ``semantics`` (the same code the reference interpreter runs) for the
answer and puts a literal in its place. If the operation would fail at run
time (``1 / 0``, ``1 + "a"``) the expression is left alone, so the program
still fails at the right moment with the right message.
"""

from __future__ import annotations

from . import faults, semantics
from . import syntax as S
from .errors import EmberRuntimeError

#: Do not create folded strings or integers bigger than this (characters / bits).
MAX_FOLDED_SIZE = 4096


def _small_enough(value: object) -> bool:
    if type(value) is str:
        return len(value) <= MAX_FOLDED_SIZE
    if type(value) is int:
        return value.bit_length() <= MAX_FOLDED_SIZE
    return True


def _fold_binary(node: S.Binary) -> S.Node:
    a, b = node.left.value, node.right.value
    try:
        value = semantics.binary(node.op, a, b)
    except EmberRuntimeError:
        return node
    if node.op == "-" and faults.enabled("fold-sub-swap"):
        value = b - a
    if node.op == "/" and type(a) is int and type(b) is int and faults.enabled("fold-int-div"):
        value = a // b
    if not _small_enough(value):
        return node
    return S.Literal(node.line, node.col, value)


def fold_expr(node: S.Node | None) -> S.Node | None:
    kind = type(node)
    if node is None or kind is S.Literal or kind is S.Variable or kind is S.This:
        return node
    if kind is S.Binary:
        node.left = fold_expr(node.left)
        node.right = fold_expr(node.right)
        if type(node.left) is S.Literal and type(node.right) is S.Literal:
            return _fold_binary(node)
    elif kind is S.Unary:
        node.operand = fold_expr(node.operand)
        if type(node.operand) is S.Literal:
            value = node.operand.value
            if node.op == "!":
                return S.Literal(node.line, node.col, not semantics.truthy(value))
            if semantics.is_number(value):
                return S.Literal(node.line, node.col, -value)
    elif kind is S.Logical:
        node.left = fold_expr(node.left)
        node.right = fold_expr(node.right)
        if type(node.left) is S.Literal:
            # 'a and b' is a when a is false; 'a or b' is a when a is true.
            keeps_left = semantics.truthy(node.left.value) == (node.op == "or")
            return node.left if keeps_left else node.right
    elif kind is S.Assign:
        node.value = fold_expr(node.value)
    elif kind is S.Call:
        node.callee = fold_expr(node.callee)
        node.args = [fold_expr(arg) for arg in node.args]
    elif kind is S.Get:
        node.obj = fold_expr(node.obj)
    elif kind is S.Set:
        node.obj = fold_expr(node.obj)
        node.value = fold_expr(node.value)
    elif kind is S.Index:
        node.obj = fold_expr(node.obj)
        node.index = fold_expr(node.index)
    elif kind is S.IndexSet:
        node.obj = fold_expr(node.obj)
        node.index = fold_expr(node.index)
        node.value = fold_expr(node.value)
    elif kind is S.ListLiteral:
        node.items = [fold_expr(item) for item in node.items]
    elif kind is S.SuperCall:
        node.args = [fold_expr(arg) for arg in node.args]
    elif kind is S.Lambda:
        fold_program(node.function.body)
    return node


def fold_stmt(node: S.Node) -> None:
    kind = type(node)
    if kind is S.ExprStmt or kind is S.Print:
        node.expr = fold_expr(node.expr)
    elif kind is S.Let:
        node.init = fold_expr(node.init)
    elif kind is S.Block:
        fold_program(node.stmts)
    elif kind is S.If:
        node.cond = fold_expr(node.cond)
        fold_stmt(node.then)
        if node.otherwise is not None:
            fold_stmt(node.otherwise)
    elif kind is S.While:
        node.cond = fold_expr(node.cond)
        fold_stmt(node.body)
    elif kind is S.ForRange:
        node.start = fold_expr(node.start)
        node.end = fold_expr(node.end)
        fold_stmt(node.body)
    elif kind is S.Return:
        node.value = fold_expr(node.value)
    elif kind is S.FnDecl:
        fold_program(node.function.body)
    elif kind is S.ClassDecl:
        for method in node.methods:
            fold_program(method.body)


def fold_program(stmts: list[S.Node]) -> None:
    """Fold constants in place. The tree is private to one compile, so that is safe."""
    for stmt in stmts:
        fold_stmt(stmt)
