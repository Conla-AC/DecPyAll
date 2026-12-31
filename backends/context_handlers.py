"""Recover an exception handler whose exits still belong to a context manager."""

from dataclasses import replace

from pydecall.backends.context_composition import PADDING
from pydecall.backends.exception_common import JUMPS, block
from pydecall.backends.exception_graph import _merged, _parse_handlers
from pydecall.core.errors import DecompilationError


def project_context_handler(items, entries, render):
    children = [edge for edge in entries if not edge.lasti]
    if len(children) != 1:
        return None
    child = children[0]
    offsets = {item.offset: i for i, item in enumerate(items)}
    try:
        start, stop, first = (
            offsets[v] for v in (child.start, child.end, child.target)
        )
        if not start < stop < first or items[first].opname != "PUSH_EXC_INFO":
            return None
        holder = next(
            (
                e
                for e in entries
                if e.lasti and e.start == child.target and e.depth == child.depth + 1
            ),
            None,
        )
        if holder is None:
            return None
        cleanup = offsets[holder.target]
        finish = cleanup + 3
        if [(i.opname, i.arg) for i in items[cleanup:finish]] != [
            ("COPY", 3),
            ("POP_EXCEPT", None),
            ("RERAISE", 1),
        ] or finish >= len(items):
            return None
        end = items[finish].offset
        trailer = next(
            (
                e
                for e in entries
                if e.lasti
                and e.depth == child.depth
                and e.start <= items[cleanup].offset
                and end <= e.end
            ),
            None,
        )
        if trailer is None:
            return None
        parent = offsets[trailer.target]
        if parent < finish or [i.opname for i in items[parent : parent + 2]] != [
            "PUSH_EXC_INFO",
            "WITH_EXCEPT_START",
        ]:
            return None
        owners = [
            e
            for e in entries
            if e.lasti and e.depth == child.depth and e.target == trailer.target
        ]
        edges = [
            e
            for e in entries
            if e.lasti and e.depth == child.depth + 1 and child.target <= e.start < end
        ]
        handlers, masked, expected = _parse_handlers(
            items, offsets, first, cleanup, render
        )
        actual = _merged(
            [(e.start, e.end, e.target, e.depth - child.depth, e.lasti) for e in edges],
            items,
        )
        if actual != expected:
            return None
        for h in handlers:
            if h.raising:
                continue
            tail = [i for i in items[h.continuation : h.end] if i.opname not in PADDING]
            if (
                h.swapped
                or len(tail) != 1
                or tail[0].opname not in JUMPS
                or tail[0].jump_target != child.end
                or not any(
                    e.start <= items[h.pop].offset and items[h.end].offset <= e.end
                    for e in owners
                )
            ):
                return None

        if any(
            (
                child.start < i.jump_target < child.end
                or child.target <= i.jump_target < end
            )
            for i in items[:first] + items[finish:]
            if i.jump_target is not None
        ):
            return None
        if any(
            e not in owners
            and e not in edges
            and e != child
            and (
                e.start < child.end
                and child.start < e.end
                or e.start < end
                and child.target < e.end
            )
            for e in entries
        ):
            return None
        normal = [e for e in owners if e.end <= child.target]
        cold = [e for e in owners if child.target <= e.start and e.end <= end]
        if (
            not normal
            or len(normal) + len(cold) != len(owners)
            or not any(e.end <= child.start for e in normal)
            or not any(e.start == child.end for e in normal)
        ):
            return None

        source = ["try:\n" + block(render(items, start, stop))]
        source.extend(
            h.heading
            + "\n"
            + block(render(masked, h.render_start, h.end if h.raising else h.pop))
            for h in handlers
        )
        projected = list(items)
        for i in [*range(start, stop), *range(first, finish)]:
            projected[i] = replace(
                projected[i], opname="NOP", arg=None, argval=None, jump_target=None
            )
        projected[start] = replace(
            projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
        )
        # Only the child interval and its cold cleanup changed ownership in
        # this recognition view. Leave unrelated parent gaps for its renderer.
        remaining = [
            e for e in entries if e not in cold and e not in edges and e != child
        ]
        remaining.append(normal[0]._replace(start=child.start, end=child.end))
        return tuple(projected), tuple(sorted(remaining, key=lambda e: e.start))
    except (ValueError, KeyError, IndexError, DecompilationError):
        return None
