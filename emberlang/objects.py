"""The objects that live on the VM's heap.

Numbers, booleans, nil and strings are plain immutable values. Everything that
can be changed or can point at other values is one of the classes below, and
its lifetime is decided by the collector in ``heap.py``.

When the collector frees an object it calls ``poison``. That empties the
object and so drops its references to other objects, which is what actually
releases the memory (it also breaks reference cycles). It also means that if
the collector ever frees something that is still in use, the program fails
loudly the next time it touches the object instead of quietly carrying on.
"""

from __future__ import annotations

from collections.abc import Callable

from .bytecode import FunctionProto


class Freed:
    """What a freed object's slots hold. Using one is always a bug in the VM."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<freed>"


FREED = Freed()


class Obj:
    """Base class for heap objects. ``marked`` is the collector's mark bit."""

    __slots__ = ("marked",)


class ObjUpvalue(Obj):
    """A captured variable. While the variable is still on the stack, ``slot``
    is its stack index (the upvalue is "open"). When the variable's scope ends
    the value moves into ``value`` and ``slot`` becomes -1 ("closed")."""

    __slots__ = ("slot", "value")

    def __init__(self, slot: int) -> None:
        self.marked = False
        self.slot = slot
        self.value: object = None

    def poison(self) -> None:
        self.slot = -1
        self.value = FREED


class ObjClosure(Obj):
    """A function together with the variables it captured."""

    __slots__ = ("function", "upvalues")

    def __init__(self, function: FunctionProto) -> None:
        self.marked = False
        self.function = function
        self.upvalues: list[ObjUpvalue] = []

    def poison(self) -> None:
        self.function = None
        self.upvalues = None


class ObjClass(Obj):
    __slots__ = ("name", "methods", "init", "superclass")

    def __init__(self, name: str) -> None:
        self.marked = False
        self.name = name
        self.methods: dict[str, ObjClosure] = {}
        self.init: ObjClosure | None = None
        self.superclass: ObjClass | None = None

    def poison(self) -> None:
        self.methods = None
        self.init = FREED
        self.superclass = None


class ObjInstance(Obj):
    __slots__ = ("klass", "fields")

    def __init__(self, klass: ObjClass) -> None:
        self.marked = False
        self.klass = klass
        self.fields: dict[str, object] = {}

    def poison(self) -> None:
        self.klass = None
        self.fields = None


class ObjBoundMethod(Obj):
    """A method taken off an instance without calling it: ``let m = obj.method;``"""

    __slots__ = ("receiver", "method")

    def __init__(self, receiver: ObjInstance, method: ObjClosure) -> None:
        self.marked = False
        self.receiver = receiver
        self.method = method

    def poison(self) -> None:
        self.receiver = None
        self.method = None


class ObjList(Obj):
    __slots__ = ("items",)

    def __init__(self) -> None:
        self.marked = False
        self.items: list = []

    def poison(self) -> None:
        self.items = None


class NativeFn:
    """A built-in function written in Python. Not on the heap: it lives forever."""

    __slots__ = ("name", "arity", "fn")

    def __init__(self, name: str, arity: int, fn: Callable) -> None:
        self.name = name
        self.arity = arity
        self.fn = fn
