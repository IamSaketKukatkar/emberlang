"""Resolver: works out, before the program runs, which declaration every name means.

This is a separate pass over the syntax tree. It does three jobs:

1. Links each use of a variable to its ``Decl`` (so the two engines never have
   to search by name, and can never disagree about which ``x`` is meant).
2. Marks a variable as *captured* when an inner function uses it; the compiler
   needs that to keep the variable alive after its stack slot is gone.
3. Reports mistakes that can be seen without running anything: an unknown
   name, ``return`` outside a function, ``break`` outside a loop, and so on.
"""

from __future__ import annotations

from . import syntax as S
from .errors import CompileError, Diagnostic
from .lexer import MAX_ERRORS

#: Built-in functions, in the order of their global slots.
NATIVE_NAMES = ("clock", "len", "push", "pop", "str", "floor", "sqrt", "type")


class GlobalTable:
    """Every global name and its slot number. A REPL session keeps one of these."""

    def __init__(self) -> None:
        self.by_name: dict[str, S.Decl] = {}
        self.names: list[str] = []
        for name in NATIVE_NAMES:
            self.declare(name)

    def declare(self, name: str) -> S.Decl:
        decl = self.by_name.get(name)
        if decl is None:
            decl = S.Decl(name, True, len(self.names), None)
            self.by_name[name] = decl
            self.names.append(name)
        return decl

    def snapshot(self) -> int:
        return len(self.names)

    def restore(self, size: int) -> None:
        """Forget globals declared after ``snapshot`` (used when a compile fails)."""
        for name in self.names[size:]:
            del self.by_name[name]
        del self.names[size:]


class Resolver:
    def __init__(self, table: GlobalTable, repl: bool = False) -> None:
        self.table = table
        self.repl = repl
        self.scopes: list[dict[str, S.Decl]] = []
        self.function: S.Function | None = None
        self.class_kind: str | None = None  # None, "class" or "subclass"
        self.loop_depth = 0
        self.errors: list[Diagnostic] = []

    def error(self, message: str, node: S.Node) -> None:
        if len(self.errors) < MAX_ERRORS:
            self.errors.append(Diagnostic(message, node.line, node.col))

    # --- entry point -----------------------------------------------------------

    def resolve(self, stmts: list[S.Node]) -> None:
        # Top-level names are visible to the whole script, so two functions can
        # call each other whatever order they are written in.
        seen: set[str] = set()
        for stmt in stmts:
            if isinstance(stmt, S.Let | S.FnDecl | S.ClassDecl):
                if stmt.name in seen and not self.repl:
                    self.error(f"'{stmt.name}' is already defined", stmt)
                seen.add(stmt.name)
                stmt.decl = self.table.declare(stmt.name)
        for stmt in stmts:
            self.stmt(stmt)
        if self.errors:
            raise CompileError(self.errors)

    # --- scopes ------------------------------------------------------------------

    def declare(self, name: str, node: S.Node) -> S.Decl:
        scope = self.scopes[-1]
        if name in scope:
            self.error(f"'{name}' is already declared in this scope", node)
        decl = S.Decl(name, False, -1, self.function)
        scope[name] = decl
        return decl

    def lookup(self, name: str, node: S.Node) -> S.Decl | None:
        for scope in reversed(self.scopes):
            decl = scope.get(name)
            if decl is not None:
                if decl.owner is not self.function:
                    decl.captured = True
                return decl
        decl = self.table.by_name.get(name)
        if decl is None:
            self.error(f"undefined variable '{name}'", node)
        return decl

    # --- statements --------------------------------------------------------------

    def stmt(self, node: S.Node) -> None:
        kind = type(node)
        if kind is S.ExprStmt or kind is S.Print:
            self.expr(node.expr)
        elif kind is S.Let:
            if node.init is not None:
                self.expr(node.init)
            if self.scopes:
                node.decl = self.declare(node.name, node)
        elif kind is S.Block:
            self.scopes.append({})
            for inner in node.stmts:
                self.stmt(inner)
            self.scopes.pop()
        elif kind is S.If:
            self.expr(node.cond)
            self.stmt(node.then)
            if node.otherwise is not None:
                self.stmt(node.otherwise)
        elif kind is S.While:
            self.expr(node.cond)
            self.loop_depth += 1
            self.stmt(node.body)
            self.loop_depth -= 1
        elif kind is S.ForRange:
            self.expr(node.start)
            self.expr(node.end)
            self.scopes.append({})
            node.decl = self.declare(node.name, node)
            self.loop_depth += 1
            self.stmt(node.body)
            self.loop_depth -= 1
            self.scopes.pop()
        elif kind is S.Break or kind is S.Continue:
            if self.loop_depth == 0:
                word = "break" if kind is S.Break else "continue"
                self.error(f"'{word}' can only be used inside a loop", node)
        elif kind is S.Return:
            if self.function is None:
                self.error("'return' can only be used inside a function", node)
            elif node.value is not None and self.function.kind == "init":
                self.error("'init' cannot return a value", node)
            if node.value is not None:
                self.expr(node.value)
        elif kind is S.FnDecl:
            if self.scopes:  # declared first, so the function can call itself
                node.decl = self.declare(node.name, node)
            self.resolve_function(node.function)
        elif kind is S.ClassDecl:
            self.class_decl(node)
        else:  # pragma: no cover - the parser only builds the kinds above
            raise AssertionError(f"unknown statement {kind.__name__}")

    def resolve_function(self, fn: S.Function) -> None:
        outer_function, outer_loops = self.function, self.loop_depth
        self.function = fn
        self.loop_depth = 0
        scope: dict[str, S.Decl] = {}
        self.scopes.append(scope)
        if fn.kind in ("method", "init"):
            fn.this_decl = S.Decl("this", False, -1, fn)
            scope["this"] = fn.this_decl
        fn.param_decls = [self.declare(name, fn) for name in fn.params]
        for stmt in fn.body:
            self.stmt(stmt)
        self.scopes.pop()
        self.function, self.loop_depth = outer_function, outer_loops

    def class_decl(self, node: S.ClassDecl) -> None:
        if self.scopes:
            node.decl = self.declare(node.name, node)
        outer_kind = self.class_kind
        self.class_kind = "class"
        if node.superclass is not None:
            if node.superclass.name == node.name:
                self.error("a class cannot inherit from itself", node.superclass)
            self.expr(node.superclass)
            self.class_kind = "subclass"
            # 'super' is a hidden variable that the methods capture.
            node.super_decl = S.Decl("super", False, -1, self.function)
            self.scopes.append({"super": node.super_decl})
        names: set[str] = set()
        for method in node.methods:
            if method.name in names:
                self.error(f"method '{method.name}' is defined twice", method)
            names.add(method.name)
            self.resolve_function(method)
        if node.superclass is not None:
            self.scopes.pop()
        self.class_kind = outer_kind

    # --- expressions -------------------------------------------------------------

    def expr(self, node: S.Node) -> None:
        kind = type(node)
        if kind is S.Literal:
            return
        if kind is S.Variable:
            node.decl = self.lookup(node.name, node)
        elif kind is S.Assign:
            self.expr(node.value)
            node.decl = self.lookup(node.name, node)
        elif kind is S.Binary or kind is S.Logical:
            self.expr(node.left)
            self.expr(node.right)
        elif kind is S.Unary:
            self.expr(node.operand)
        elif kind is S.Call:
            self.expr(node.callee)
            for arg in node.args:
                self.expr(arg)
        elif kind is S.Get:
            self.expr(node.obj)
        elif kind is S.Set:
            self.expr(node.obj)
            self.expr(node.value)
        elif kind is S.Index:
            self.expr(node.obj)
            self.expr(node.index)
        elif kind is S.IndexSet:
            self.expr(node.obj)
            self.expr(node.index)
            self.expr(node.value)
        elif kind is S.ListLiteral:
            for item in node.items:
                self.expr(item)
        elif kind is S.Lambda:
            self.resolve_function(node.function)
        elif kind is S.This:
            if self.class_kind is None:
                self.error("'this' can only be used inside a method", node)
            else:
                node.decl = self.lookup("this", node)
        elif kind is S.SuperCall:
            if self.class_kind != "subclass":
                self.error("'super' can only be used in a class that has a superclass", node)
            else:
                node.this_decl = self.lookup("this", node)
                node.super_decl = self.lookup("super", node)
            for arg in node.args:
                self.expr(arg)
        else:  # pragma: no cover
            raise AssertionError(f"unknown expression {kind.__name__}")


def resolve(stmts: list[S.Node], table: GlobalTable, repl: bool = False) -> None:
    """Resolve a parsed program in place. Raises CompileError on static mistakes."""
    Resolver(table, repl).resolve(stmts)
