"""Random program generator for the differential fuzzer.

``generate(seed)`` returns the text of a valid Ember program. The same seed
always gives the same program.

The generator keeps track of which variables are in scope and what type each
one holds, so nearly every program it writes compiles and runs to the end.
That matters: a program that stops with an error on line 3 tests very little.
About one program in four also gets a few *risky* statements that may fail at
run time (wrong types, a missing property, division by zero), because the
engines must agree on error messages and positions too.

The programs are built to lean on the parts of the VM that are easy to get
wrong: closures that capture loop variables, variables that shadow each other,
``break`` out of nested scopes, method calls through ``super``, lists of
objects (for the garbage collector), and constant expressions (for the folder).
"""

from __future__ import annotations

import random

INT, FLOAT, STR, BOOL, NIL = "int", "float", "str", "bool", "nil"
FN0 = ("fn", 0, INT)
LIST_INT = ("list", INT)

_MODULUS = 1000003
_STRINGS = [
    '""',
    '"a"',
    '"ember"',
    '"x y"',
    '"héllo"',
    '"\U0001f525"',
    '"tab\\t"',
    '"q\\"q"',
    '"Z"',
]
_FLOATS = ["0.0", "0.5", "1.5", "2.25", "0.1", "3.0", "100.0", "0.001"]
_INTS = [0, 1, 1, 2, 2, 3, 4, 5, 7, 10, 16, 100, 255, 1000, 65536, 2147483647, 9007199254740993]


class _Class:
    def __init__(self, name: str, parent: _Class | None) -> None:
        self.name = name
        self.parent = parent
        self.nargs = 0
        self.fields: list[str] = list(parent.fields) if parent else []
        self.methods: dict[str, int] = dict(parent.methods) if parent else {}


class ProgramGenerator:
    def __init__(self, seed: int, size: int = 40) -> None:
        self.r = random.Random(seed)  # noqa: S311 - test data, not security
        self.out: list[str] = []
        self.indent = 0
        self.counter = 0
        self.scopes: list[dict[str, object]] = [{}]
        self.protected: set[str] = set()
        self.classes: list[_Class] = []
        self.fn_depth = 0
        self.loop_depth = 0
        self.block_depth = 0
        self.this_class: _Class | None = None
        self.method_limit = 0
        self.budget = size
        self.risky = self.r.random() < 0.25

    # --- bookkeeping ---------------------------------------------------------------

    def emit(self, line: str) -> None:
        self.out.append("  " * self.indent + line)

    def fresh(self, prefix: str) -> str:
        self.counter += 1
        return f"{prefix}{self.counter}"

    def visible(self) -> dict[str, object]:
        merged: dict[str, object] = {}
        for scope in self.scopes:
            merged.update(scope)
        return merged

    def names(self, wanted: object) -> list[str]:
        return [name for name, kind in self.visible().items() if kind == wanted]

    def assignable(self, wanted: object) -> list[str]:
        return [name for name in self.names(wanted) if name not in self.protected]

    def new_name(self, prefix: str) -> str:
        """A name for a new variable. Sometimes reuses an outer name, to test shadowing."""
        if len(self.scopes) > 1 and self.r.random() < 0.12:
            current = self.scopes[-1]
            outer = [n for n in self.visible() if n not in current and n not in self.protected]
            if outer:
                return self.r.choice(outer)
        return self.fresh(prefix)

    def chance(self, p: float) -> bool:
        return self.r.random() < p

    # --- expressions ---------------------------------------------------------------

    def int_literal(self) -> str:
        return str(self.r.choice(_INTS))

    def int_leaf(self) -> str:
        choices = self.names(INT)
        if self.this_class and self.this_class.fields and self.chance(0.4):
            return "this." + self.r.choice(self.this_class.fields)
        if choices and self.chance(0.7):
            return self.r.choice(choices)
        return self.int_literal()

    def args(self, count: int, depth: int) -> str:
        return ", ".join(self.int_expr(depth - 1) for _ in range(count))

    def call_of(self, result: object, depth: int) -> str | None:
        """A call to some visible function that returns ``result``."""
        options = [
            (name, kind)
            for name, kind in self.visible().items()
            if isinstance(kind, tuple) and kind[0] == "fn" and kind[2] == result
        ]
        if not options:
            return None
        name, kind = self.r.choice(options)
        return f"{name}({self.args(kind[1], depth)})"

    def instance_expr(self, depth: int) -> tuple[str, _Class] | None:
        options = [
            (n, k[1]) for n, k in self.visible().items() if isinstance(k, tuple) and k[0] == "inst"
        ]
        if self.this_class and self.chance(0.5):
            options.append(("this", self.this_class))
        if options:
            return self.r.choice(options)
        if self.classes and depth > 0:
            klass = self.r.choice(self.classes)
            return f"{klass.name}({self.args(klass.nargs, depth)})", klass
        return None

    def method_call(self, depth: int) -> str | None:
        found = self.instance_expr(depth)
        if found is None:
            return None
        text, klass = found
        names = sorted(klass.methods)
        if text == "this":
            # Inside a method, only call methods with a lower number: no endless recursion.
            names = [n for n in names if int(n[1:]) < self.method_limit]
        if names and self.chance(0.7):
            name = self.r.choice(names)
            return f"{text}.{name}({self.args(klass.methods[name], depth)})"
        if klass.fields:
            return f"{text}.{self.r.choice(klass.fields)}"
        return None

    def int_expr(self, depth: int) -> str:
        r = self.r
        if depth <= 0 or self.chance(0.22):
            return self.int_leaf()
        pick = r.randrange(100)
        a = self.int_expr(depth - 1)
        if pick < 26:
            return f"({a} {r.choice('+-')} {self.int_expr(depth - 1)})"
        if pick < 34:
            if self.chance(0.5):
                return f"({a} * {r.randrange(10)})"
            return f"(({a} * {self.int_expr(depth - 1)}) % {_MODULUS})"
        if pick < 40:
            return f"({a} % {r.choice([2, 3, 7, 10, 97])})"
        if pick < 44:
            return f"(-{a})"
        if pick < 50:
            lists = [
                n for n, k in self.visible().items() if isinstance(k, tuple) and k[0] == "list"
            ]
            strings = self.names(STR)
            if lists or strings:
                return f"len({r.choice(lists + strings)})"
            return f"len({r.choice(_STRINGS)})"
        if pick < 60:
            return self.call_of(INT, depth) or a
        if pick < 70:
            return self.method_call(depth) or a
        if pick < 76:
            lists = self.names(LIST_INT)
            if lists:
                xs = r.choice(lists)
                return f"{xs}[{a} % len({xs})]"
            return a
        if pick < 79:
            return f"floor({self.float_expr(depth - 1)})"
        if pick < 84:
            targets = self.assignable(INT)
            if targets:
                return f"({r.choice(targets)} = {a})"
            return a
        if pick < 88:
            return f"({self.bool_expr(depth - 1)} and {a} or {self.int_expr(depth - 1)})"
        if pick < 92:
            closures = [n for n, k in self.visible().items() if k == ("list", FN0)]
            if closures:
                fs = r.choice(closures)
                return f"{fs}[{a} % len({fs})]()"
            return f"({self.fn_expr(0, depth - 1)})()"
        # Literal arithmetic, for the constant folder.
        op = r.choice(["+", "-", "*", "%"])
        right = r.choice([1, 2, 3, 7, 10]) if op == "%" else r.choice(_INTS)
        return f"({self.int_literal()} {op} {right})"

    def float_expr(self, depth: int) -> str:
        r = self.r
        names = self.names(FLOAT)
        if depth <= 0 or self.chance(0.3):
            return r.choice(names) if names and self.chance(0.6) else r.choice(_FLOATS)
        pick = r.randrange(100)
        a = self.float_expr(depth - 1)
        if pick < 40:
            return f"({a} {r.choice('+-*')} {self.float_expr(depth - 1)})"
        if pick < 55:
            return f"({a} / {r.choice(['2.0', '3', '0.5', '7.0'])})"
        if pick < 65:
            return f"({self.int_expr(depth - 1)} / {r.choice([2, 3, 4, 10])})"
        if pick < 75:
            return f"({self.int_expr(depth - 1)} * {r.choice(_FLOATS)})"
        if pick < 82:
            return f"sqrt(({a} * {a}))"
        if pick < 88:
            b = self.float_expr(depth - 1)
            return f"({a} / (({b} * {b}) + 1.0))"
        if pick < 93:
            return f"(-{a})"
        return f"({r.choice(_FLOATS)} {r.choice('+-*/')} {r.choice(['0.5', '2.0', '3', '1.5'])})"

    def str_expr(self, depth: int) -> str:
        r = self.r
        names = self.names(STR)
        if depth <= 0 or self.chance(0.3):
            return r.choice(names) if names and self.chance(0.6) else r.choice(_STRINGS)
        pick = r.randrange(100)
        if pick < 35:
            small = r.choice(_STRINGS) if self.chance(0.6) else f"str({self.int_expr(depth - 1)})"
            return f"({self.str_expr(depth - 1)} + {small})"
        if pick < 55:
            return f"str({self.any_expr(depth - 1)})"
        if pick < 65:
            return f'"ember"[{self.int_expr(depth - 1)} % 5]'
        if pick < 75:
            return f"type({self.any_expr(depth - 1)})"
        if pick < 85:
            return f"({r.choice(_STRINGS)} + {r.choice(_STRINGS)})"
        return (
            f"({self.bool_expr(depth - 1)} and {self.str_expr(depth - 1)} or {r.choice(_STRINGS)})"
        )

    def bool_expr(self, depth: int) -> str:
        r = self.r
        names = self.names(BOOL)
        if depth <= 0 or self.chance(0.2):
            return r.choice(names) if names and self.chance(0.6) else r.choice(["true", "false"])
        pick = r.randrange(100)
        if pick < 40:
            op = r.choice(["<", "<=", ">", ">=", "==", "!="])
            return f"({self.int_expr(depth - 1)} {op} {self.int_expr(depth - 1)})"
        if pick < 50:
            op = r.choice(["<", "<=", ">", ">=", "==", "!="])
            return f"({self.float_expr(depth - 1)} {op} {self.float_expr(depth - 1)})"
        if pick < 58:
            op = r.choice(["<", "<=", ">", ">=", "==", "!="])
            return f"({self.str_expr(depth - 1)} {op} {self.str_expr(depth - 1)})"
        if pick < 68:
            return f"(!{self.bool_expr(depth - 1)})"
        if pick < 84:
            op = r.choice(["and", "or"])
            return f"({self.bool_expr(depth - 1)} {op} {self.bool_expr(depth - 1)})"
        if pick < 94:
            op = r.choice(["==", "!="])
            return f"({self.any_expr(depth - 1)} {op} {self.any_expr(depth - 1)})"
        op = r.choice(["<", "<=", ">", ">=", "==", "!="])
        return f"({self.int_literal()} {op} {self.int_literal()})"

    def fn_expr(self, params: int, depth: int) -> str:
        """An expression whose value is a function of ``params`` ints returning an int."""
        wanted = ("fn", params, INT)
        names = self.names(wanted)
        if names and self.chance(0.4):
            return self.r.choice(names)
        made = self.call_of(wanted, depth) if depth > 0 and self.chance(0.3) else None
        if made:
            return made
        scope = {self.fresh("p"): INT for _ in range(params)}
        saved = self.loop_depth
        self.scopes.append(scope)
        self.fn_depth += 1
        self.loop_depth = 0
        body = self.int_expr(max(depth, 1))
        self.loop_depth = saved
        self.fn_depth -= 1
        self.scopes.pop()
        return f"fn({', '.join(scope)}) {{ return {body}; }}"

    def list_expr(self, element: object, depth: int) -> str:
        names = self.names(("list", element))
        if names and self.chance(0.3):
            return self.r.choice(names)
        count = self.r.randrange(1, 5)
        return "[" + ", ".join(self.expr(element, depth - 1) for _ in range(count)) + "]"

    def expr(self, kind: object, depth: int) -> str:
        if kind == INT:
            return self.int_expr(depth)
        if kind == FLOAT:
            return self.float_expr(depth)
        if kind == STR:
            return self.str_expr(depth)
        if kind == BOOL:
            return self.bool_expr(depth)
        if kind == NIL:
            return "nil"
        if kind[0] == "list":
            return self.list_expr(kind[1], depth)
        if kind[0] == "fn":
            if kind[2] == INT:
                return self.fn_expr(kind[1], depth)
            return self.call_of(kind, depth) or "nil"
        klass = kind[1]
        return f"{klass.name}({self.args(klass.nargs, depth)})"

    def any_expr(self, depth: int) -> str:
        pick = self.r.randrange(100)
        if pick < 30:
            return self.int_expr(depth)
        if pick < 45:
            return self.float_expr(depth)
        if pick < 60:
            return self.str_expr(depth)
        if pick < 72:
            return self.bool_expr(depth)
        if pick < 78:
            return "nil"
        names = list(self.visible())
        if names and pick < 92:
            return self.r.choice(names)
        if self.classes:
            return self.r.choice(self.classes).name
        return self.r.choice(["len", "str", "[]", "[nil, true]"])

    def random_type(self) -> object:
        pick = self.r.randrange(100)
        if pick < 40:
            return INT
        if pick < 50:
            return FLOAT
        if pick < 62:
            return STR
        if pick < 70:
            return BOOL
        if pick < 80:
            return LIST_INT
        if pick < 84:
            return ("list", STR)
        if pick < 88:
            return ("list", LIST_INT)
        if pick < 93 and self.classes:
            klass = self.r.choice(self.classes)
            return self.r.choice([("inst", klass), ("list", ("inst", klass))])
        if pick < 97:
            return ("fn", self.r.randrange(3), INT)
        return NIL

    # --- statements ----------------------------------------------------------------

    def block(self, count: int, scope: dict[str, object] | None = None) -> None:
        """Emit ``count`` statements one level deeper, in a new scope."""
        self.scopes.append(scope if scope is not None else {})
        self.indent += 1
        self.block_depth += 1
        for _ in range(count):
            self.statement()
        self.block_depth -= 1
        self.indent -= 1
        self.scopes.pop()

    def statement(self) -> None:
        self.budget -= 1
        r = self.r
        nested = self.block_depth < 3 and self.budget > 0
        pick = r.randrange(100)
        if pick < 20:
            self.let_statement()
        elif pick < 32:
            self.assign_statement()
        elif pick < 46:
            self.emit(f"print {self.any_expr(3)};")
        elif pick < 53 and nested:
            self.if_statement()
        elif pick < 57 and nested and self.loop_depth < 2:
            self.while_statement()
        elif pick < 63 and nested and self.loop_depth < 2:
            self.for_statement()
        elif pick < 68 and nested and self.fn_depth < 2:
            self.fn_statement()
        elif pick < 71 and self.block_depth == 0 and self.fn_depth == 0 and len(self.classes) < 4:
            self.class_statement()
        elif pick < 77:
            self.mutate_statement()
        elif pick < 80 and nested and self.loop_depth < 2:
            self.closure_loop()
        elif pick < 84 and self.loop_depth > 0:
            self.emit(f"if {self.bool_expr(2)} {{ {r.choice(['break', 'continue'])}; }}")
        elif pick < 87 and self.fn_depth > 0:
            self.emit(f"if {self.bool_expr(2)} {{ return {self.int_expr(2)}; }}")
        elif pick < 90 and nested:
            self.emit("{")
            self.block(r.randrange(1, 4))
            self.emit("}")
        elif pick < 94:
            self.emit(f"{self.any_expr(2)};")
        elif self.risky and self.chance(0.5):
            self.risky_statement()
        else:
            self.emit(f"print {self.int_expr(3)};")

    def let_statement(self) -> None:
        kind = self.random_type()
        value = self.expr(kind, 3)
        if value == "nil":
            kind = NIL
        name = self.new_name("v")
        self.emit(f"let {name} = {value};")
        self.scopes[-1][name] = kind

    def assign_statement(self) -> None:
        kind = self.r.choice([INT, INT, FLOAT, STR, BOOL, LIST_INT])
        targets = self.assignable(kind)
        if not targets:
            self.emit(f"print {self.expr(kind, 2)};")
            return
        if kind == INT and self.chance(0.3):
            # 'x = x + 1;' and 'x = x - 2;' have instructions of their own.
            name = self.r.choice(targets)
            self.emit(f"{name} = {name} {self.r.choice('+-')} {self.r.randrange(1, 4)};")
            return
        self.emit(f"{self.r.choice(targets)} = {self.expr(kind, 3)};")

    def if_statement(self) -> None:
        r = self.r
        self.emit(f"if {self.bool_expr(3)} {{")
        self.block(r.randrange(1, 4))
        while self.chance(0.25):
            self.emit(f"}} else if {self.bool_expr(2)} {{")
            self.block(r.randrange(1, 3))
        if self.chance(0.5):
            self.emit("} else {")
            self.block(r.randrange(1, 3))
        self.emit("}")

    def while_statement(self) -> None:
        r = self.r
        counter = self.fresh("w")
        limit = r.randrange(1, 6)
        self.emit(f"let {counter} = 0;")
        self.scopes[-1][counter] = INT
        self.protected.add(counter)
        style = r.randrange(4)
        if style == 3:
            # Counting down.
            self.out[-1] = "  " * self.indent + f"let {counter} = {limit};"
            self.emit(f"while {counter} > 0 {{")
            self.indent += 1
            self.emit(f"{counter} = {counter} - 1;")
            self.indent -= 1
            self.loop_depth += 1
            self.block(r.randrange(1, 4))
            self.loop_depth -= 1
            self.emit("}")
            return
        if style == 0:
            self.emit(f"while {counter} < {limit} {{")
        elif style == 1:
            self.emit(f"while !({counter} >= {limit}) {{")
        else:
            self.emit("while true {")
        self.indent += 1
        self.emit(f"{counter} = {counter} + 1;")
        if style == 2:
            self.emit(f"if {counter} > {limit} {{ break; }}")
        self.indent -= 1
        self.loop_depth += 1
        self.block(r.randrange(1, 4))
        self.loop_depth -= 1
        self.emit("}")

    def for_statement(self) -> None:
        r = self.r
        name = self.fresh("i")
        start = r.randrange(0, 3)
        lists = [n for n, k in self.visible().items() if isinstance(k, tuple) and k[0] == "list"]
        if lists and self.chance(0.3):
            self.emit(f"for {name} in 0..len({r.choice(lists)}) {{")
        elif self.chance(0.15):
            self.emit(f"for {name} in ({self.int_expr(1)} % 4)..({self.int_expr(1)} % 6) {{")
        else:
            self.emit(f"for {name} in {start}..{start + r.randrange(0, 6)} {{")
        self.protected.add(name)
        self.loop_depth += 1
        self.block(r.randrange(1, 4), {name: INT})
        self.loop_depth -= 1
        self.emit("}")

    def closure_loop(self) -> None:
        """Closures made in a loop, called after it: each must keep its own variable."""
        r = self.r
        fs = self.fresh("fs")
        i = self.fresh("i")
        t = self.fresh("t")
        self.emit(f"let {fs} = [];")
        self.emit(f"for {i} in 0..{r.randrange(1, 5)} {{")
        self.indent += 1
        self.scopes.append({i: INT})
        self.protected.add(i)
        self.emit(f"let {t} = {self.int_expr(2)};")
        self.scopes[-1][t] = INT
        if self.chance(0.3):
            self.emit(f"if {self.bool_expr(2)} {{ {r.choice(['break', 'continue'])}; }}")
        body = f"(({i} * 10) + {t})" if self.chance(0.5) else f"({t} = ({t} + {i}))"
        self.emit(f"push({fs}, fn() {{ return ({body} + {self.int_expr(1)}); }});")
        self.scopes.pop()
        self.indent -= 1
        self.emit("}")
        self.scopes[-1][fs] = ("list", FN0)
        j = self.fresh("i")
        self.emit(f"for {j} in 0..len({fs}) {{ print {fs}[{j}](); }}")

    def fn_statement(self) -> None:
        r = self.r
        name = self.fresh("f")
        if self.chance(0.12):
            # Bounded recursion.
            self.emit(f"fn {name}(n) {{")
            self.emit("  if n < 1 or n > 25 { return n; }")
            self.emit(f"  return {name}(n - 1) + (n % 7);")
            self.emit("}")
            self.scopes[-1][name] = ("fn", 1, INT)
            return
        params: dict[str, object] = {self.fresh("p"): INT for _ in range(r.randrange(3))}
        arity = len(params)  # the dict doubles as the body's scope and will grow
        result: object = FN0 if self.chance(0.15) else INT
        self.emit(f"fn {name}({', '.join(params)}) {{")
        saved_loops, saved_blocks = self.loop_depth, self.block_depth
        self.loop_depth = 0
        self.fn_depth += 1
        self.scopes.append(params)
        self.indent += 1
        self.block_depth += 1
        for _ in range(r.randrange(1, 5)):
            self.statement()
        self.emit(f"return {self.expr(result, 3)};")
        if self.chance(0.1):
            self.emit(f"print {self.int_literal()};")  # dead code after return
        self.block_depth -= 1
        self.indent -= 1
        self.scopes.pop()
        self.fn_depth -= 1
        self.loop_depth, self.block_depth = saved_loops, saved_blocks
        self.emit("}")
        self.scopes[-1][name] = ("fn", arity, result)

    def class_statement(self) -> None:
        r = self.r
        parent = r.choice(self.classes) if self.classes and self.chance(0.5) else None
        klass = _Class(self.fresh("C"), parent)
        klass.nargs = r.randrange(3)
        params = [self.fresh("p") for _ in range(klass.nargs)]
        head = f"class {klass.name} < {parent.name} {{" if parent else f"class {klass.name} {{"
        self.emit(head)
        self.indent += 1
        saved = (self.loop_depth, self.block_depth, self.this_class, self.method_limit)
        self.loop_depth = 0
        self.fn_depth += 1
        self.block_depth += 1

        self.emit(f"init({', '.join(params)}) {{")
        self.indent += 1
        self.scopes.append(dict.fromkeys(params, INT))
        self.this_class = None  # fields do not exist yet, so do not read them
        if parent:
            self.emit(f"super.init({self.args(parent.nargs, 2)});")
        for _ in range(r.randrange(1, 4)):
            field = self.fresh("x")
            self.emit(f"this.{field} = {self.int_expr(2)};")
            klass.fields.append(field)
        self.emit("this.link = nil;")
        self.emit("this.items = [];")
        self.scopes.pop()
        self.indent -= 1
        self.emit("}")

        self.this_class = klass
        numbers = sorted({r.randrange(5) for _ in range(r.randrange(1, 4))})
        for number in numbers:
            name = f"m{number}"
            # An override must take the same number of arguments as the original.
            count = klass.methods.get(name, r.randrange(3))
            method_params = {self.fresh("p"): INT for _ in range(count)}
            self.method_limit = number
            self.emit(f"{name}({', '.join(method_params)}) {{")
            self.scopes.append(method_params)
            self.indent += 1
            for _ in range(r.randrange(0, 3)):
                self.statement()
            if self.chance(0.5):
                field = r.choice(klass.fields)
                self.emit(f"this.{field} = {self.int_expr(2)};")
            if self.chance(0.3):
                self.emit(f"push(this.items, {self.int_expr(2)});")
            result = self.int_expr(3)
            if parent and name in parent.methods and self.chance(0.7):
                result = f"(super.{name}({self.args(count, 2)}) + {result})"
            self.emit(f"return {result};")
            self.indent -= 1
            self.scopes.pop()
            self.emit("}")
            klass.methods[name] = count

        self.loop_depth, self.block_depth, self.this_class, self.method_limit = saved
        self.fn_depth -= 1
        self.indent -= 1
        self.emit("}")
        self.classes.append(klass)

    def mutate_statement(self) -> None:
        r = self.r
        visible = self.visible()
        lists = [(n, k[1]) for n, k in visible.items() if isinstance(k, tuple) and k[0] == "list"]
        instances = [
            (n, k[1]) for n, k in visible.items() if isinstance(k, tuple) and k[0] == "inst"
        ]
        pick = r.randrange(6)
        if pick < 2 and lists:
            name, element = r.choice(lists)
            self.emit(f"push({name}, {self.expr(element, 2)});")
        elif pick == 2 and lists:
            name, element = r.choice(lists)
            index = f"{self.int_expr(1)} % len({name})"
            self.emit(f"{name}[{index}] = {self.expr(element, 2)};")
        elif pick == 3 and lists:
            name, _ = r.choice(lists)
            self.emit(f"if len({name}) > 1 {{ print pop({name}); }}")
        elif instances:
            name, klass = r.choice(instances)
            choice = r.randrange(4)
            if choice == 0:
                self.emit(f"{name}.{r.choice(klass.fields)} = {self.int_expr(2)};")
            elif choice == 1:
                other = r.choice(self.classes)
                self.emit(f"{name}.link = {other.name}({self.args(other.nargs, 1)});")
            elif choice == 2:
                self.emit(f"push({name}.items, {self.int_expr(2)}); print {name}.items;")
            else:
                self.emit(f"print {name}.link; print {name}.{r.choice(klass.fields)};")
        else:
            self.emit(f"print {self.str_expr(2)};")

    def risky_statement(self) -> None:
        """A statement that may well fail at run time. The engines must agree on how."""
        r = self.r
        a, b = self.any_expr(2), self.any_expr(2)
        self.emit(
            r.choice(
                [
                    f"print {self.int_expr(2)} / {self.int_expr(2)};",
                    f"print {self.int_expr(2)} % {self.int_expr(1)};",
                    f"print {a} {r.choice(['+', '-', '*', '/', '%', '<', '>=', '<=', '>'])} {b};",
                    f"print -{a};",
                    f"print {a}.nope;",
                    f"print {a}.nope({b});",
                    f"print {a}({self.int_expr(1)});",
                    f"print {a}[{b}];",
                    f"{a}.field = {b};",
                    f"print len({a});",
                    f"print floor({a});",
                    f"for i in {a}..{b} {{ print i; }}",
                    f"print pop({a});",
                    f"print sqrt({a});",
                ]
            )
        )

    # --- whole program -------------------------------------------------------------

    def program(self) -> str:
        while self.budget > 0:
            self.statement()
        for name, kind in self.scopes[0].items():
            if not (isinstance(kind, tuple) and kind[0] == "fn"):
                self.emit(f"print {name};")
        return "\n".join(self.out) + "\n"


def generate(seed: int, size: int = 40) -> str:
    """The text of one random, valid Ember program."""
    return ProgramGenerator(seed, size).program()
