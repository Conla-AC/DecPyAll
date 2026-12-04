"""Recover a loop-protected handler while preserving its iterator stack."""

import sys
from dataclasses import replace

from pydecall.backends.exception_common import block
from pydecall.backends.exception_graph import _merged, _parse_handlers
from pydecall.core.errors import DecompilationError


def render_loop_handler(items, entries, render):
    projected = project_loop_handler(items, entries, render)
    return render(projected, 0, len(projected))


def project_loop_handler(items, entries, render):
    offsets = {item.offset: i for i, item in enumerate(items)}
    primary = [e for e in entries if not e.lasti]
    secondary = [e for e in entries if e.lasti]
    try:
        iterator_depth = 2 if sys.version_info[:2] >= (3, 15) else 1
        if len(primary) != 1 or primary[0].depth != iterator_depth:
            raise ValueError("Requires one iterator-protected region")
        region = primary[0]
        start, stop, first = (
            offsets[v] for v in (region.start, region.end, region.target)
        )
        loops = [
            i
            for i, item in enumerate(items[:start])
            if item.opname == "FOR_ITER"
            and item.jump_target in offsets
            and stop < offsets[item.jump_target] < first
        ]
        if len(loops) != 1:
            raise ValueError("Protected region has no unique enclosing iterator")
        head = items[loops[0]].offset
        while stop < first and items[stop].opname in {
            "NOP",
            "NOT_TAKEN",
            "EXTENDED_ARG",
        }:
            stop += 1
        breaking = items[stop].opname in {"POP_TOP", "POP_ITER"}
        if not breaking and (
            items[stop].opname != "JUMP_BACKWARD" or items[stop].jump_target != head
        ):
            raise ValueError("Normal protected exit is not loop continuation")
        cleanup = offsets[max(e.target for e in secondary)]
        if [(i.opname, i.arg) for i in items[cleanup : cleanup + 3]] != [
            ("COPY", 3),
            ("POP_EXCEPT", None),
            ("RERAISE", 1),
        ]:
            raise ValueError("Loop unwind trailer differs")
        handlers, masked, expected = _parse_handlers(
            items, offsets, first, cleanup, render
        )
        if any(e.depth != iterator_depth + 1 for e in secondary):
            raise ValueError("Handler does not preserve iterator stack")
        actual = _merged(
            [
                (e.start, e.end, e.target, e.depth - iterator_depth, e.lasti)
                for e in secondary
            ],
            items,
        )
        if actual != expected:
            raise ValueError("Loop handler cleanup graph differs")
        source = ["try:\n" + block(render(items, start, stop))]
        for handler in handlers:
            tail = [
                item
                for item in items[handler.continuation : handler.end]
                if item.opname in {"JUMP_BACKWARD"}
                or item.opname not in {"EXTENDED_ARG", "NOP", "NOT_TAKEN"}
            ]
            if (
                handler.swapped
                or len(tail) != 1
                or tail[0].opname != "JUMP_BACKWARD"
                or tail[0].jump_target != head
            ):
                raise ValueError("Handler exit does not resume same iterator")
            source.append(
                handler.heading
                + "\n"
                + block(render(masked, handler.render_start, handler.pop))
            )
        if breaking:
            source.append("else:\n" + block(["break"]))
        projected = list(items)
        for index in range(start, stop):
            projected[index] = replace(projected[index], opname="NOP")
        if not breaking:
            projected[stop] = replace(projected[stop], opname="NOP", jump_target=None)
        else:
            projected[stop] = replace(projected[stop], opname="REGION_BREAK_EXIT")
        projected[start] = replace(
            projected[start],
            opname="SOURCE_BLOCK",
            arg=None,
            argval=tuple(source),
            jump_target=None,
        )
        for index in range(first, cleanup + 3):
            projected[index] = replace(projected[index], opname="NOP")
        return tuple(projected)
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(f"Loop handler region not implemented: {exc}") from exc


def compose_loop_handlers(items, entries, render):
    """Remove proven loop-handler leaves from a private recognition graph."""
    from pydecall.backends.exception_regions import render_exception_region

    current, pending = items, list(entries)
    iterator_depth = 2 if sys.version_info[:2] >= (3, 15) else 1
    targets = sorted({e.target for e in entries if not e.lasti})
    leaves = [e for e in entries if not e.lasti and e.depth == iterator_depth]
    if not leaves:
        raise DecompilationError("No supported loop-handler leaf")
    for region in leaves:
        limit = next(
            (target for target in targets if target > region.target),
            items[-1].offset + items[-1].size,
        )
        edges = [e for e in pending if e.lasti and region.target <= e.start < limit]
        current = project_loop_handler(current, [region, *edges], render)
        pending = [e for e in pending if e != region and e not in edges]
    if pending:
        return render_exception_region(current, tuple(pending), render)
    return render(current, 0, len(current))
