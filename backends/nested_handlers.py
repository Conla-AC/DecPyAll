"""Reduce a typed handler leaf only after proving its active-exception owner."""

from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, block
from pydecall.backends.exception_graph import _merged, _parse_handlers

_GAPS = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}


def project_active_handler_leaf(items, entries, render):
    offsets = {item.offset: i for i, item in enumerate(items)}
    primaries = [e for e in entries if not e.lasti]
    secondary = [e for e in entries if e.lasti]
    for child in sorted(primaries, key=lambda e: (-e.depth, e.start)):
        if child.depth < 1:
            continue
        candidates = [
            e
            for e in secondary
            if e.depth == child.depth + 1 and e.start >= child.target
        ]
        if not candidates:
            continue
        trailers = sorted(
            {
                e.target
                for e in candidates
                if e.target in offsets
                and [
                    (i.opname, i.arg)
                    for i in items[offsets[e.target] : offsets[e.target] + 3]
                ]
                == [("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]
            }
        )
        if not trailers:
            continue
        cleanup_value = trailers[0]
        candidates = [e for e in candidates if child.target <= e.start < cleanup_value]
        if not candidates:
            continue
        cleanup_value = max(e.target for e in candidates)
        cleanup = offsets[cleanup_value]
        join = cleanup + 3
        if join >= len(items):
            continue
        begin, stop, first = (
            offsets[v] for v in (child.start, child.end, child.target)
        )
        if [(i.opname, i.arg) for i in items[cleanup:join]] != [
            ("COPY", 3),
            ("POP_EXCEPT", None),
            ("RERAISE", 1),
        ]:
            continue
        owner_edges = [
            e
            for e in secondary
            if e.depth == child.depth and e.start <= child.end < e.end
        ]
        owners = []
        for edge in owner_edges:
            if not any(
                e.target == edge.target
                and e.depth == child.depth
                and e.start <= cleanup_value
                and e.end >= items[join].offset
                for e in secondary
            ):
                continue
            for parent in primaries:
                if (
                    parent.depth == child.depth - 1
                    and parent.target < child.start
                    and child.target < edge.target
                    and parent.target in offsets
                    and items[offsets[parent.target]].opname == "PUSH_EXC_INFO"
                    and any(
                        e.target == edge.target
                        and e.depth == child.depth
                        and e.start <= parent.target < e.end
                        for e in secondary
                    )
                    and not any(
                        i.opname == "POP_EXCEPT"
                        for i in items[offsets[parent.target] : begin]
                    )
                ):
                    owners.append((parent, edge))
        if len(owners) != 1:
            continue
        parent, owner = owners[0]
        if any(
            e is not child and child.start <= e.start < items[join].offset
            for e in primaries
        ):
            continue
        normal = [i for i in items[stop:first] if i.opname not in _GAPS]
        abrupt = len(normal) == 1 and (normal[0].opname, normal[0].arg) == (
            "RAISE_VARARGS",
            0,
        )
        if not abrupt and (
            len(normal) != 1
            or normal[0].opname not in JUMPS
            or normal[0].jump_target != items[join].offset
        ):
            continue
        handlers, masked, expected = _parse_handlers(
            items, offsets, first, cleanup, render
        )
        actual = _merged(
            [
                (e.start, e.end, e.target, e.depth - child.depth, e.lasti)
                for e in candidates
            ],
            items,
        )
        if actual != expected:
            continue
        source = ["try:\n" + block(render(items, begin, stop))]
        valid = True
        for handler in handlers:
            tail = [
                i
                for i in items[handler.continuation : handler.end]
                if i.opname not in _GAPS
            ]
            compatible = len(tail) == 1 and (
                (tail[0].opname, tail[0].arg) == ("RAISE_VARARGS", 0)
                if abrupt
                else tail[0].opname in JUMPS
                and tail[0].jump_target == items[join].offset
            )
            if handler.raising or handler.swapped or not compatible:
                valid = False
                break
            source.append(
                handler.heading
                + "\n"
                + block(render(masked, handler.render_start, handler.pop))
            )
        if not valid:
            continue
        projected = list(items)
        erased = (
            list(range(begin, stop)) + list(range(first, join))
            if abrupt
            else range(begin, join)
        )
        for i in erased:
            projected[i] = replace(
                projected[i], opname="NOP", arg=None, argval=None, jump_target=None
            )
        projected[begin] = replace(
            projected[begin], opname="SOURCE_BLOCK", argval=tuple(source)
        )
        pending = []
        start, end = child.start, items[join].offset
        for edge in entries:
            if edge == child or edge in candidates:
                continue
            if (
                edge.lasti
                and edge.depth == child.depth
                and edge.target == owner.target
                and edge.start < end
                and edge.end > start
            ):
                if start <= edge.start and edge.end <= end:
                    continue
                if edge.start < start and edge.end <= end:
                    edge = edge._replace(end=start)
                elif edge.start >= start and edge.end > end:
                    edge = edge._replace(start=end)
            pending.append(edge)
        pending.append(owner._replace(start=start, end=end))
        groups = {}
        for edge in pending:
            groups.setdefault((edge.target, edge.depth, edge.lasti), []).append(edge)
        result = []
        for group in groups.values():
            merged = []
            for edge in sorted(group, key=lambda e: e.start):
                if (
                    merged
                    and merged[-1].end <= edge.start
                    and all(
                        i.opname in _GAPS
                        for i in projected
                        if merged[-1].end <= i.offset < edge.start
                    )
                ):
                    merged[-1] = merged[-1]._replace(end=edge.end)
                else:
                    merged.append(edge)
            result.extend(merged)
        return tuple(projected), tuple(sorted(result, key=lambda e: (e.start, e.end)))
    return None
