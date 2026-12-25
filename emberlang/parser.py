"""Parser: tokens to syntax tree.

Expressions use Pratt parsing (also called precedence climbing): each token
kind has a binding strength, and one loop decides whether the next operator
belongs to the expression being built or to an outer one. Statements use plain
recursive descent.

After an error the parser skips ahead to the next statement and carries on, so
one run can report several mistakes.
"""

from __future__ import annotations

from . import syntax as S
from .errors import CompileError, Diagnostic
from .lexer import MAX_ERRORS, Token

#: Deepest nesting of expressions and blocks. Keeps every later stage (which
#: all walk the tree recursively) well inside Python's own recursion limit.
MAX_DEPTH = 100

# Binding strength of each infix operator; higher binds tighter.
_OR, _AND, _EQUALITY, _COMPARISON, _TERM, _FACTOR, _UNARY, _CALL = range(1, 9)
_INFIX = {
    "or": _OR,
    "and": _AND,
    "==": _EQUALITY,
    "!=": _EQUALITY,
    "<": _COMPARISON,
    "<=": _COMPARISON,
    ">": _COMPARISON,
    ">=": _COMPARISON,
    "+": _TERM,
    "-": _TERM,
    "*": _FACTOR,
    "/": _FACTOR,
    "%": _FACTOR,
    "(": _CALL,
    ".": _CALL,
    "[": _CALL,
}
_STATEMENT_STARTS = frozenset(
    {"class", "fn", "let", "for", "if", "while", "print", "return", "break", "continue"}
)


class _Abort(Exception):
    """Unwinds to the statement loop after a syntax error."""


class Parser:
    def __init__(self, tokens: list[Token], repl: bool = False) -> None:
        self.tokens = tokens
        self.pos = 0
        self.repl = repl
        self.depth = 0
        self.errors: list[Diagnostic] = []

    # --- entry point -----------------------------------------------------------

    def parse(self) -> list[S.Node]:
        stmts: list[S.Node] = []
        while self.peek().kind != "eof" and len(self.errors) < MAX_ERRORS:
            try:
                stmts.append(self.declaration())
            except _Abort:
                self.depth = 0
                self.synchronize()
        if self.errors:
            raise CompileError(self.errors)
        return stmts

    # --- token helpers -----------------------------------------------------------

    def peek(self) -> Token:
        return self.tokens[self.pos]

    def advance(self) -> Token:
        tok = self.tokens[self.pos]
        if tok.kind != "eof":
            self.pos += 1
        return tok

    def check(self, kind: str) -> bool:
        return self.tokens[self.pos].kind == kind

    def match(self, kind: str) -> bool:
        if self.tokens[self.pos].kind == kind:
            self.advance()
            return True
        return False

    def fail(self, message: str, tok: Token | None = None) -> _Abort:
        tok = tok or self.peek()
        self.errors.append(Diagnostic(message, tok.line, tok.col))
        return _Abort()

    def expect(self, kind: str, what: str) -> Token:
        tok = self.peek()
        if tok.kind != kind:
            found = "end of file" if tok.kind == "eof" else f"'{tok.text or tok.kind}'"
            raise self.fail(f"expected {what} but found {found}")
        return self.advance()

    def enter(self) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.fail("this code is nested too deeply")

    def synchronize(self) -> None:
        """Skip tokens until something that looks like the start of a statement."""
        previous = self.advance()
        while self.peek().kind != "eof":
            if previous.kind == ";" or self.peek().kind in _STATEMENT_STARTS:
                return
            previous = self.advance()

    # --- statements --------------------------------------------------------------

    def declaration(self) -> S.Node:
        tok = self.peek()
        if tok.kind == "let":
            return self.let_statement()
        if tok.kind == "fn" and self.tokens[self.pos + 1].kind == "ident":
            self.advance()
            name = self.advance()
            function = self.function_rest(name.text, "function", name)
            return S.FnDecl(name.line, name.col, name.text, function)
        if tok.kind == "class":
            return self.class_statement()
        return self.statement()

    def let_statement(self) -> S.Node:
        self.advance()
        name = self.expect("ident", "a variable name")
        init = self.expression() if self.match("=") else None
        self.expect(";", "';' after the variable declaration")
        return S.Let(name.line, name.col, name.text, init)

    def class_statement(self) -> S.Node:
        self.advance()
        name = self.expect("ident", "a class name")
        superclass = None
        if self.match("<"):
            parent = self.expect("ident", "a superclass name")
            superclass = S.Variable(parent.line, parent.col, parent.text)
        self.expect("{", "'{' before the class body")
        methods: list[S.Function] = []
        while not self.check("}") and not self.check("eof"):
            method = self.expect("ident", "a method name")
            kind = "init" if method.text == "init" else "method"
            methods.append(self.function_rest(method.text, kind, method))
        self.expect("}", "'}' after the class body")
        return S.ClassDecl(name.line, name.col, name.text, superclass, methods)

    def function_rest(self, name: str | None, kind: str, at: Token) -> S.Function:
        """Parse ``(params) { body }``; the name (if any) is already consumed."""
        self.expect("(", "'(' before the parameter list")
        params: list[str] = []
        if not self.check(")"):
            while True:
                params.append(self.expect("ident", "a parameter name").text)
                if not self.match(","):
                    break
        self.expect(")", "')' after the parameter list")
        body = self.block()
        return S.Function(at.line, at.col, name, params, body, kind)

    def block(self) -> list[S.Node]:
        self.expect("{", "'{'")
        self.enter()
        stmts: list[S.Node] = []
        while not self.check("}") and not self.check("eof"):
            stmts.append(self.declaration())
        self.expect("}", "'}' to close the block")
        self.depth -= 1
        return stmts

    def block_node(self) -> S.Block:
        tok = self.peek()
        return S.Block(tok.line, tok.col, self.block())

    def statement(self) -> S.Node:
        tok = self.peek()
        kind = tok.kind
        if kind == "print":
            self.advance()
            expr = self.expression()
            self.expect(";", "';' after the value to print")
            return S.Print(tok.line, tok.col, expr)
        if kind == "{":
            return self.block_node()
        if kind == "if":
            return self.if_statement()
        if kind == "while":
            self.advance()
            cond = self.expression()
            return S.While(tok.line, tok.col, cond, self.block_node())
        if kind == "for":
            self.advance()
            name = self.expect("ident", "a loop variable name")
            self.expect("in", "'in' after the loop variable")
            start = self.expression()
            dots = self.expect("..", "'..' between the range bounds")
            end = self.expression()
            return S.ForRange(dots.line, dots.col, name.text, start, end, self.block_node())
        if kind == "return":
            self.advance()
            value = None if self.check(";") else self.expression()
            self.expect(";", "';' after the return value")
            return S.Return(tok.line, tok.col, value)
        if kind == "break" or kind == "continue":
            self.advance()
            self.expect(";", f"';' after '{kind}'")
            return S.Break(tok.line, tok.col) if kind == "break" else S.Continue(tok.line, tok.col)
        expr = self.expression()
        if self.repl and self.check("eof"):
            return S.Print(tok.line, tok.col, expr)  # the REPL echoes a bare expression
        self.expect(";", "';' after the expression")
        return S.ExprStmt(tok.line, tok.col, expr)

    def if_statement(self) -> S.Node:
        tok = self.advance()
        self.enter()
        cond = self.expression()
        then = self.block_node()
        otherwise: S.Node | None = None
        if self.match("else"):
            otherwise = self.if_statement() if self.check("if") else self.block_node()
        self.depth -= 1
        return S.If(tok.line, tok.col, cond, then, otherwise)

    # --- expressions -------------------------------------------------------------

    def expression(self) -> S.Node:
        """Assignment is the loosest level and groups to the right: a = b = c."""
        self.enter()
        target = self.binary(_OR)
        if self.check("="):
            equals = self.advance()
            value = self.expression()
            if isinstance(target, S.Variable):
                target = S.Assign(target.line, target.col, target.name, value)
            elif isinstance(target, S.Get):
                target = S.Set(target.line, target.col, target.obj, target.name, value)
            elif isinstance(target, S.Index):
                target = S.IndexSet(target.line, target.col, target.obj, target.index, value)
            else:
                raise self.fail("this is not something that can be assigned to", equals)
        self.depth -= 1
        return target

    def binary(self, min_strength: int) -> S.Node:
        """The Pratt loop: parse a prefix, then absorb operators at least this strong."""
        saved_depth = self.depth
        self.enter()
        left = self.prefix()
        while True:
            op = self.peek()
            strength = _INFIX.get(op.kind, 0)
            if strength < min_strength:
                break
            self.enter()  # a long chain a+b+c+... builds a deep tree, so it counts
            self.advance()
            if op.kind == "(":
                left = S.Call(op.line, op.col, left, self.arguments())
            elif op.kind == ".":
                name = self.expect("ident", "a property name after '.'")
                left = S.Get(name.line, name.col, left, name.text)
            elif op.kind == "[":
                index = self.expression()
                self.expect("]", "']' after the index")
                left = S.Index(op.line, op.col, left, index)
            elif op.kind == "and" or op.kind == "or":
                left = S.Logical(op.line, op.col, op.kind, left, self.binary(strength + 1))
            else:
                left = S.Binary(op.line, op.col, op.kind, left, self.binary(strength + 1))
        self.depth = saved_depth
        return left

    def arguments(self) -> list[S.Node]:
        args: list[S.Node] = []
        if not self.check(")"):
            while True:
                args.append(self.expression())
                if not self.match(","):
                    break
        self.expect(")", "')' after the arguments")
        return args

    def prefix(self) -> S.Node:
        tok = self.advance()
        kind = tok.kind
        if kind == "int" or kind == "float" or kind == "string":
            return S.Literal(tok.line, tok.col, tok.value)
        if kind == "ident":
            return S.Variable(tok.line, tok.col, tok.text)
        if kind == "true" or kind == "false":
            return S.Literal(tok.line, tok.col, kind == "true")
        if kind == "nil":
            return S.Literal(tok.line, tok.col, None)
        if kind == "(":
            inner = self.expression()
            self.expect(")", "')' to close the bracket")
            return inner
        if kind == "-" or kind == "!":
            return S.Unary(tok.line, tok.col, kind, self.binary(_UNARY))
        if kind == "[":
            items: list[S.Node] = []
            while not self.check("]"):
                items.append(self.expression())
                if not self.match(","):
                    break
            self.expect("]", "']' to close the list")
            return S.ListLiteral(tok.line, tok.col, items)
        if kind == "this":
            return S.This(tok.line, tok.col)
        if kind == "fn":
            return S.Lambda(tok.line, tok.col, self.function_rest(None, "lambda", tok))
        if kind == "super":
            self.expect(".", "'.' after 'super'")
            name = self.expect("ident", "a method name after 'super.'")
            paren = self.expect("(", "'(' (super can only be used to call a method)")
            args = self.arguments()
            return S.SuperCall(name.line, name.col, name.text, args, paren.line, paren.col)
        found = "end of file" if kind == "eof" else f"'{tok.text or kind}'"
        raise self.fail(f"expected an expression but found {found}", tok)


def parse(tokens: list[Token], repl: bool = False) -> list[S.Node]:
    """Parse a whole program. Raises CompileError with every syntax error found."""
    return Parser(tokens, repl).parse()
