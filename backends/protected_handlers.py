"""Project an inline typed handler nested inside one protected outer body."""

from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, block
from pydecall.backends.exception_graph import _merged, _parse_handlers
from pydecall.core.errors import DecompilationError

_PADDING = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}


def project_protected_handler(items, entries, render):
    offsets = {item.offset: i for i, item in enumerate(items)}
    primaries = [e for e in entries if e.depth == 0 and not e.lasti]
    targets = sorted({e.target for e in primaries})
    if len(targets) != 2:
        return None
    child_target, parent_target = targets
    first, parent = offsets[child_target], offsets[parent_target]
    if items[parent].opname != "PUSH_EXC_INFO" or items[parent + 1].opname != "POP_TOP":
        return None
    children = [e for e in primaries if e.target == child_target]
    owners = [e for e in primaries if e.target == parent_target]
    if len(children) != 1:
        return None
    child = children[0]
    edges = [e for e in entries if e.lasti and child_target <= e.start < parent_target]
    if not edges or any(e.depth != 1 for e in edges):
        return None
    try:
        start, stop = offsets[child.start], offsets[child.end]
        cleanup = offsets[max(e.target for e in edges)]
        finish = cleanup + 3
        if items[first].opname != "PUSH_EXC_INFO":
            return None
        if not start < stop <= first < cleanup < finish <= parent:
            return None
        if [(i.opname, i.arg) for i in items[cleanup:finish]] != [
            ("COPY", 3),
            ("POP_EXCEPT", None),
            ("RERAISE", 1),
        ]:
            return None
        handlers, masked, expected = _parse_handlers(
            items, offsets, first, cleanup, render
        )
        if (
            _merged(
                [(e.start, e.end, e.target, e.depth, e.lasti) for e in edges], items
            )
            != expected
        ):
            return None

        def covered(begin, end):
            return any(e.start <= begin and end <= e.end for e in owners)

        # The outer owner must protect propagation through the child unwind,
        # each successful handler exit, and the child's normal else suite.
        if not covered(
            items[cleanup].offset, items[finish - 1].offset + items[finish - 1].size
        ):
            return None
        prior = [e for e in owners if e.end <= child.start]
        if not prior or any(
            i.opname not in _PADDING
            for i in items[offsets[max(e.end for e in prior)] : start]
        ):
            return None
        joins = set()
        clauses = []
        for h in handlers:
            tail = [
                i for i in items[h.continuation : h.end] if i.opname not in _PADDING
            ]
            if h.raising or h.swapped or len(tail) != 1 or tail[0].opname not in JUMPS:
                return None
            join = offsets.get(tail[0].jump_target)
            if join is None or not stop <= join < first:
                return None
            if not covered(
                items[h.pop].offset, items[h.end - 1].offset + items[h.end - 1].size
            ):
                return None
            joins.add(join)
            clauses.append(
                h.heading + "\n" + block(render(masked, h.render_start, h.pop))
            )
        if len(joins) != 1:
            return None
        join = joins.pop()
        if stop < join and not covered(child.end, items[join].offset):
            return None
        source = ["try:\n" + block(render(items, start, stop)), *clauses]
        otherwise = render(items, stop, join)
        if otherwise:
            source.append("else:\n" + block(otherwise))
        erased = [
            (child.start, items[join].offset),
            (child.target, items[finish - 1].offset + items[finish - 1].size),
        ]
        if any(
            e not in owners
            and e != child
            and e not in edges
            and any(e.start < right and left < e.end for left, right in erased)
            for e in entries
        ):
            return None
        projected = list(items)
        for i in [*range(start, join), *range(first, finish)]:
            projected[i] = replace(
                projected[i], opname="NOP", arg=None, argval=None, jump_target=None
            )
        projected[start] = replace(
            projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
        )
        spans = sorted(
            [(e.start, e.end) for e in owners] + [(child.start, items[join].offset)]
        )
        begin, end = spans[0]
        for left, right in spans[1:]:
            if left > end and any(
                i.opname not in _PADDING | {"RETURN_VALUE", "RETURN_CONST"}
                for i in projected[offsets[end] : offsets[left]]
            ):
                return None
            end = max(end, right)
        remaining = [
            e for e in entries if e not in owners and e != child and e not in edges
        ]
        remaining.append(owners[0]._replace(start=begin, end=end))
        return tuple(projected), tuple(
            sorted(remaining, key=lambda e: (e.start, e.end))
        )
    except (ValueError, KeyError, IndexError, DecompilationError):
        return None
