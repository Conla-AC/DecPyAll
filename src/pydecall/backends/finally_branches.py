"""Match conditional finalizer copies as graphs, including duplicated exits."""

from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, block
from pydecall.core.compat import dataclass, zip
from pydecall.core.errors import UnbalancedStackError

_MARKERS = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
_TERMINALS = {"RETURN_VALUE", "RETURN_CONST", "RAISE_VARARGS"}


@dataclass(frozen=True, slots=True)
class Node:
    origin: int
    part: int
    count: int
    key: tuple


class _Graph:
    def __init__(self, instructions, parts):
        self.instructions = instructions
        self.nodes = []
        self.starts = {}
        self.labels = {}
        for index, item in enumerate(instructions):
            self.starts[index] = self.labels[item.offset] = len(self.nodes)
            keys = parts(item)
            for part, key in enumerate(keys):
                if item.jump_target is not None:
                    key = ("branch", item.opname)
                self.nodes.append(Node(index, part, len(keys), key))

    def target(self, cursor):
        item = self.instructions[self.nodes[cursor].origin]
        return self.labels[item.jump_target]

    def hop(self, cursor, low, high):
        seen = set()
        while low <= cursor < high:
            item = self.instructions[self.nodes[cursor].origin]
            if item.opname not in _MARKERS | JUMPS:
                return cursor
            if cursor in seen:
                raise ValueError("Unproductive finalizer jump cycle")
            seen.add(cursor)
            cursor = self.target(cursor) if item.opname in JUMPS else cursor + 1
        raise ValueError("Finalizer path escapes its verified region")

    def successors(self, cursor):
        item = self.instructions[self.nodes[cursor].origin]
        if item.opname in _TERMINALS:
            return ()
        if item.opname in JUMPS:
            return (self.target(cursor),)
        if item.jump_target is not None:
            return cursor + 1, self.target(cursor)
        return (cursor + 1,)

    def corresponding_exits(
        self, normal, exceptional, normal_limits, exceptional_limits
    ):
        work, seen, exits = [(normal, exceptional)], set(), set()
        budget = max(32, len(self.nodes) * 8)
        while work:
            left, right = work.pop()
            left = self.hop(left, *normal_limits)
            right = self.hop(right, *exceptional_limits)
            if (left, right) in seen:
                continue
            seen.add((left, right))
            if len(seen) > budget:
                raise ValueError("Finalizer correspondence budget exceeded")
            rhs = self.instructions[self.nodes[right].origin]
            if (rhs.opname, rhs.arg) == ("RERAISE", 0):
                exits.add(left)
                continue
            if self.nodes[left].key != self.nodes[right].key:
                raise ValueError(
                    "Conditional finalizer copies have different operations"
                )
            left_next, right_next = self.successors(left), self.successors(right)
            if len(left_next) != len(right_next):
                raise ValueError("Conditional finalizer edge counts differ")
            work.extend(zip(left_next, right_next, strict=True))
        if not exits:
            raise ValueError("No common finalizer fallthrough exit")
        return sorted(exits)

    def equivalent_continuations(self, left, right, limits):
        work, seen = [(left, right)], set()
        while work:
            left, right = work.pop()
            left, right = self.hop(left, *limits), self.hop(right, *limits)
            if (left, right) in seen:
                continue
            seen.add((left, right))
            if len(seen) > max(32, len(self.nodes) * 8):
                raise ValueError("Continuation comparison budget exceeded")
            if self.nodes[left].key != self.nodes[right].key:
                raise ValueError("Finalizer continuations are not equivalent")
            left_next, right_next = self.successors(left), self.successors(right)
            if len(left_next) != len(right_next):
                raise ValueError("Finalizer continuation edges differ")
            work.extend(zip(left_next, right_next, strict=True))

    def continuation_view(self, cursor, limits, *, whole_region=False):
        work, reached = [cursor], set()
        while work:
            current = work.pop()
            if current in reached:
                continue
            if not limits[0] <= current < limits[1]:
                raise ValueError("Continuation escapes normal code area")
            reached.add(current)
            work.extend(self.successors(current))
        origins = {}
        for current in reached:
            node = self.nodes[current]
            origins.setdefault(node.origin, set()).add(node.part)
        first, end = min(origins), max(origins) + 1
        masked = list(self.instructions)
        begin_mask = self.nodes[limits[0]].origin if whole_region else first
        end_mask = self.nodes[limits[1]].origin if whole_region else end
        for index in range(begin_mask, end_mask):
            if index not in origins:
                masked[index] = replace(masked[index], opname="NOP")
            elif len(origins[index]) != len(self._origin_parts(index)):
                item = masked[index]
                if item.opname != "STORE_FAST_LOAD_FAST" or origins[index] != {1}:
                    raise ValueError(
                        "Continuation splits an unsupported fused operation"
                    )
                masked[index] = replace(item, opname="LOAD_FAST", argval=item.argval[1])
        return tuple(masked), first, end

    def _origin_parts(self, origin):
        first = self.starts[origin]
        return range(self.nodes[first].count)


def finalizer_source(instructions, handler, cleanup, render):
    """Render compiler unwind exits as internal region ends, not user returns."""
    for item in instructions[handler + 1 : cleanup]:
        if item.opname in {"RETURN_VALUE", "RETURN_CONST", "POP_EXCEPT"}:
            raise ValueError("Suppressing finalizer transfers are not modeled")
    virtual = tuple(
        replace(item, opname="REGION_EXIT")
        if (item.opname, item.arg) == ("RERAISE", 0) and handler < index < cleanup
        else item
        for index, item in enumerate(instructions)
    )
    return render(virtual, handler + 1, cleanup)


def render_branched_finally(instructions, start, stop, handler, cleanup, render, parts):
    """Use exception-copy control flow, proving each normal continuation separately."""
    graph = _Graph(instructions, parts)
    normal_limits = graph.starts[stop], graph.starts[handler]
    exceptional_limits = graph.starts[handler + 1], graph.starts[cleanup]
    exits = graph.corresponding_exits(
        graph.starts[stop],
        graph.starts[handler + 1],
        normal_limits,
        exceptional_limits,
    )
    for cursor in exits[1:]:
        graph.equivalent_continuations(exits[0], cursor, normal_limits)
    finalizer = finalizer_source(instructions, handler, cleanup, render)
    try:
        tried = render(instructions, start, stop)
    except UnbalancedStackError:
        for cursor in exits:
            node = graph.nodes[cursor]
            if node.part or instructions[node.origin].opname != "RETURN_VALUE":
                raise ValueError(
                    "Held return value has inconsistent branch exits"
                ) from None
        tried = render(instructions, start, stop, tail_return=True)
        outside = []
    else:
        view, begin, end = graph.continuation_view(exits[0], normal_limits)
        outside = render(view, begin, end)
    return (
        render(instructions, 0, start)
        + [
            "try:\n" + block(tried),
            "finally:\n" + block(finalizer),
        ]
        + outside
    )
