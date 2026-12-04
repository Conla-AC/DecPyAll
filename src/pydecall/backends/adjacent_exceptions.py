"""Compose disjoint typed handler regions with proven normal continuations."""

from pydecall.backends.exception_common import JUMPS, block, signature
from pydecall.backends.exception_graph import _merged, _parse_handlers
from pydecall.core.compat import zip
from pydecall.core.errors import DecompilationError


def render_adjacent_handlers(items, entries, render):
    offsets = {item.offset: i for i, item in enumerate(items)}
    primary = sorted((e for e in entries if not e.lasti), key=lambda e: e.start)
    secondary = [e for e in entries if e.lasti]
    used, cursor, result = [], 0, []
    normal_end = offsets[min(e.target for e in primary)]
    try:
        if any(e.depth != 0 for e in primary):
            raise ValueError("Protected stack is not empty")
        for position, region in enumerate(primary):
            start, stop, first = (
                offsets[v] for v in (region.start, region.end, region.target)
            )
            next_handler = min(
                (e.target for e in primary if e.target > region.target),
                default=items[-1].offset + items[-1].size,
            )
            edges = [e for e in secondary if region.target <= e.start < next_handler]
            if not edges or any(e.depth != 1 for e in edges):
                raise ValueError("Handler unwind depth differs")
            cleanup = offsets[max(e.target for e in edges)]
            if [(i.opname, i.arg) for i in items[cleanup : cleanup + 3]] != [
                ("COPY", 3),
                ("POP_EXCEPT", None),
                ("RERAISE", 1),
            ]:
                raise ValueError("Handler unwind trailer differs")
            handlers, masked, expected = _parse_handlers(
                items, offsets, first, cleanup, render
            )
            if (
                _merged(
                    [(e.start, e.end, e.target, e.depth, e.lasti) for e in edges], items
                )
                != expected
            ):
                raise ValueError("Handler cleanup intervals differ")
            used.extend(edges)
            joins, bodies = set(), []
            for handler in handlers:
                tail = [
                    item
                    for item in items[handler.continuation : handler.end]
                    if item.opname not in {"EXTENDED_ARG", "NOP", "NOT_TAKEN"}
                ]
                if len(tail) == 1 and tail[0].opname in JUMPS:
                    join = offsets[tail[0].jump_target]
                else:
                    keys = [signature(i) for i in tail]
                    join = normal_end - len(keys)
                    gaps = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
                    active = [
                        i
                        for i in range(stop, normal_end)
                        if items[i].opname not in gaps
                    ]
                    if keys and len(active) >= len(keys):
                        join = active[-len(keys)]
                    if (
                        not keys
                        or [
                            signature(i)
                            for i in items[join:normal_end]
                            if i.opname not in gaps
                        ]
                        != keys
                    ):
                        raise ValueError("Duplicated continuation differs")
                if not stop <= join < normal_end or handler.swapped:
                    raise ValueError("Abrupt handler or escaping join not modeled")
                joins.add(join)
                bodies.append(render(masked, handler.render_start, handler.pop))
            if len(joins) != 1:
                raise ValueError("Handler continuations do not agree")
            join = joins.pop()
            if not cursor <= start < stop:
                raise ValueError("Protected regions overlap")
            result += render(items, cursor, start)
            result.append("try:\n" + block(render(items, start, stop)))
            result.extend(
                h.heading + "\n" + block(body)
                for h, body in zip(handlers, bodies, strict=True)
            )
            otherwise = render(items, stop, join)
            if otherwise:
                result.append("else:\n" + block(otherwise))
            cursor = join
            if position + 1 == len(primary):
                result += render(items, cursor, normal_end)
            elif cursor > offsets[primary[position + 1].start]:
                raise ValueError("Continuation crosses next protected region")
        if len(used) != len(secondary):
            raise ValueError("Unconsumed exception edges")
        return result
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Adjacent handler composition not implemented: {exc}"
        ) from exc
