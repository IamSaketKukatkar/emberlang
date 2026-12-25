"""The syntax tree: one small class per kind of expression and statement.

Every node stores ``line`` and ``col``: the place a runtime error for that
node is reported at (the operator of ``a + b``, the ``(`` of a call, the name
after the dot in ``a.b``). Both engines read the position from the same node,
which is why they always agree on it.

Fields named ``decl`` (and ``this_decl`` and so on) start empty and are filled
in by the resolver.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class Decl:
    """One declared variable. The resolver links every use of a name to its Decl.

    ``owner`` is the Function node the variable lives in (None for the script
    itself). ``captured`` becomes True when an inner function uses it, which
    tells the compiler the variable must survive its stack slot.
    """

    __slots__ = ("name", "is_global", "index", "owner", "captured")

    def __init__(self, name: str, is_global: bool, index: int, owner: object) -> None:
        self.name = name
        self.is_global = is_global
        self.index = index
        self.owner = owner
        self.captured = False

    def __repr__(self) -> str:
        return f"Decl({self.name!r}, global={self.is_global})"


@dataclass(slots=True, eq=False)
class Node:
    line: int
    col: int


# --- expressions ---------------------------------------------------------------


@dataclass(slots=True, eq=False)
class Literal(Node):
    value: object


@dataclass(slots=True, eq=False)
class ListLiteral(Node):
    items: list[Node]


@dataclass(slots=True, eq=False)
class Variable(Node):
    name: str
    decl: Decl | None = None


@dataclass(slots=True, eq=False)
class Assign(Node):
    name: str
    value: Node
    decl: Decl | None = None


@dataclass(slots=True, eq=False)
class Unary(Node):
    op: str
    operand: Node


@dataclass(slots=True, eq=False)
class Binary(Node):
    op: str
    left: Node
    right: Node


@dataclass(slots=True, eq=False)
class Logical(Node):
    op: str
    left: Node
    right: Node


@dataclass(slots=True, eq=False)
class Call(Node):
    callee: Node
    args: list[Node]


@dataclass(slots=True, eq=False)
class Get(Node):
    obj: Node
    name: str


@dataclass(slots=True, eq=False)
class Set(Node):
    obj: Node
    name: str
    value: Node


@dataclass(slots=True, eq=False)
class Index(Node):
    obj: Node
    index: Node


@dataclass(slots=True, eq=False)
class IndexSet(Node):
    obj: Node
    index: Node
    value: Node


@dataclass(slots=True, eq=False)
class This(Node):
    decl: Decl | None = None


@dataclass(slots=True, eq=False)
class SuperCall(Node):
    """``super.method(args)``. ``line``/``col`` is the method name; the call has its own."""

    method: str
    args: list[Node]
    call_line: int
    call_col: int
    this_decl: Decl | None = None
    super_decl: Decl | None = None


@dataclass(slots=True, eq=False)
class Function(Node):
    """A function body. ``kind`` is function, lambda, method or init."""

    name: str | None
    params: list[str]
    body: list[Node]
    kind: str
    param_decls: list[Decl] = field(default_factory=list)
    this_decl: Decl | None = None


@dataclass(slots=True, eq=False)
class Lambda(Node):
    function: Function


# --- statements ----------------------------------------------------------------


@dataclass(slots=True, eq=False)
class ExprStmt(Node):
    expr: Node


@dataclass(slots=True, eq=False)
class Print(Node):
    expr: Node


@dataclass(slots=True, eq=False)
class Let(Node):
    name: str
    init: Node | None
    decl: Decl | None = None


@dataclass(slots=True, eq=False)
class Block(Node):
    stmts: list[Node]


@dataclass(slots=True, eq=False)
class If(Node):
    cond: Node
    then: Block
    otherwise: Node | None


@dataclass(slots=True, eq=False)
class While(Node):
    cond: Node
    body: Block


@dataclass(slots=True, eq=False)
class ForRange(Node):
    """``for name in start..end { body }``. ``line``/``col`` is the ``..`` token."""

    name: str
    start: Node
    end: Node
    body: Block
    decl: Decl | None = None


@dataclass(slots=True, eq=False)
class Break(Node):
    pass


@dataclass(slots=True, eq=False)
class Continue(Node):
    pass


@dataclass(slots=True, eq=False)
class Return(Node):
    value: Node | None


@dataclass(slots=True, eq=False)
class FnDecl(Node):
    name: str
    function: Function
    decl: Decl | None = None


@dataclass(slots=True, eq=False)
class ClassDecl(Node):
    name: str
    superclass: Variable | None
    methods: list[Function]
    decl: Decl | None = None
    super_decl: Decl | None = None
