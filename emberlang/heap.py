"""The VM's heap and its mark-and-sweep garbage collector.

Every heap object is registered here when it is created. A collection has
three steps:

1. **Mark the roots**: everything the program can reach directly (the value
   stack, the functions being run, open upvalues, global variables).
2. **Trace**: keep a worklist of marked objects whose contents have not been
   looked at yet ("grey" objects). Take one, mark everything it points at,
   repeat until the list is empty.
3. **Sweep**: walk the list of all objects; whatever is still unmarked cannot
   be reached, so it is freed.

A collection starts when the number of live objects reaches a threshold; the
threshold then moves to twice what survived, so the collector does less work
as the heap grows. In *stress mode* a collection runs before every single
allocation, which is slow but makes a missing root fail right away.
"""

from __future__ import annotations

from collections.abc import Callable

from . import faults
from .objects import (
    Obj,
    ObjBoundMethod,
    ObjClass,
    ObjClosure,
    ObjInstance,
    ObjList,
    ObjUpvalue,
)

#: Collect for the first time when this many objects are alive.
INITIAL_THRESHOLD = 1024


class Heap:
    def __init__(
        self,
        roots: Callable[[], list],
        stress: bool = False,
        threshold: int = INITIAL_THRESHOLD,
    ) -> None:
        self.roots = roots
        self.stress = stress
        self.threshold = threshold
        self.next_gc = threshold
        self.objects: list[Obj] = []
        # statistics
        self.allocated = 0
        self.freed = 0
        self.collections = 0
        self.peak_live = 0

    def track(self, obj: Obj) -> None:
        """Register a newly created object. May collect first.

        The new object is added *after* the collection, so it cannot be freed
        by it. Anything the new object is going to point at must already be
        reachable from a root at this moment; that is the rule the VM follows
        everywhere it allocates.
        """
        if self.stress or len(self.objects) >= self.next_gc:
            self.collect()
        self.objects.append(obj)
        self.allocated += 1

    def collect(self) -> int:
        """Run one full collection. Returns how many objects were freed."""
        live_before = len(self.objects)
        if live_before > self.peak_live:
            self.peak_live = live_before
        grey: list[Obj] = []
        for value in self.roots():
            if isinstance(value, Obj) and not value.marked:
                value.marked = True
                grey.append(value)
        skip_upvalues = faults.enabled("gc-skip-upvalues")
        skip_fields = faults.enabled("gc-skip-fields")
        while grey:
            obj = grey.pop()
            kind = type(obj)
            if kind is ObjInstance:
                children = [obj.klass]
                if not skip_fields:
                    children.extend(obj.fields.values())
            elif kind is ObjClosure:
                children = [] if skip_upvalues else obj.upvalues
            elif kind is ObjList:
                children = obj.items
            elif kind is ObjUpvalue:
                # An open upvalue's variable is on the stack, which is a root already.
                children = [obj.value] if obj.slot < 0 else []
            elif kind is ObjClass:
                children = [obj.superclass, *obj.methods.values()]
            elif kind is ObjBoundMethod:
                children = [obj.receiver, obj.method]
            else:  # pragma: no cover
                raise AssertionError(f"unknown heap object {kind.__name__}")
            for value in children:
                if isinstance(value, Obj) and not value.marked:
                    value.marked = True
                    grey.append(value)

        survivors: list[Obj] = []
        for obj in self.objects:
            if obj.marked:
                obj.marked = False
                survivors.append(obj)
            else:
                obj.poison()
        freed = live_before - len(survivors)
        self.objects = survivors
        self.freed += freed
        self.collections += 1
        self.next_gc = max(self.threshold, 2 * len(survivors))
        return freed

    def stats(self) -> dict[str, int]:
        return {
            "allocated": self.allocated,
            "freed": self.freed,
            "live": len(self.objects),
            "peak_live": max(self.peak_live, len(self.objects)),
            "collections": self.collections,
        }
