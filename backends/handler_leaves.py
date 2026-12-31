"""Project a single terminal-handler region before rendering enclosing control flow."""

from dataclasses import replace

from pydecall.backends.exception_common import block, signature
from pydecall.backends.exception_graph import _merged, _parse_handlers


def project_terminal_handler(items, entries, render):
    primary = [e for e in entries if not e.lasti]
    secondary = [e for e in entries if e.lasti]
    if (
        len(primary) != 1
        or primary[0].depth != 0
        or any(e.depth != 1 for e in secondary)
    ):
        return None
    offsets = {item.offset: i for i, item in enumerate(items)}
    region = primary[0]
    start, stop, first = (offsets[v] for v in (region.start, region.end, region.target))
    cleanup = len(items) - 3
    if [(i.opname, i.arg) for i in items[cleanup:]] != [
        ("COPY", 3),
        ("POP_EXCEPT", None),
        ("RERAISE", 1),
    ]:
        return None
    handlers, masked, expected = _parse_handlers(items, offsets, first, cleanup, render)
    loop_terminal = (
        stop < first
        and items[first - 1].opname == "JUMP_BACKWARD"
        and items[first - 1].jump_target < items[start].offset
    )
    conditional_terminal = (
        stop < first
        and (
            items[stop].opname == "RETURN_CONST"
            and items[stop].argval is None
            or stop + 1 < first
            and items[stop].opname in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
            and items[stop].argval is None
            and items[stop + 1].opname == "RETURN_VALUE"
        )
        and any(
            item.opname.startswith("POP_JUMP")
            and item.jump_target is not None
            and item.jump_target >= items[stop].offset
            for item in items[:start]
        )
    )
    normal_tail = [
        item
        for item in items[stop:first]
        if item.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
    ]
    composed_terminal = (
        normal_tail
        and normal_tail[-1].opname in {"RETURN_VALUE", "RETURN_CONST"}
        and (
            any(item.opname == "SOURCE_BLOCK" for item in normal_tail)
            or any(
                item.opname.startswith("POP_JUMP")
                and item.jump_target is not None
                and item.jump_target >= items[stop].offset
                for item in items[:start]
            )
        )
    )
    if not all(
        h.raising
        or (loop_terminal or conditional_terminal or composed_terminal)
        and masked[h.end - 1].opname in {"RETURN_VALUE", "RETURN_CONST"}
        for h in handlers
    ):
        return None
    actual = _merged(
        [(e.start, e.end, e.target, e.depth, e.lasti) for e in secondary], items
    )
    if actual != expected:
        return None
    if composed_terminal:
        normal_positions = [
            i
            for i in range(stop, first)
            if items[i].opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        ]
        joins = set()
        for h in handlers:
            tail = [
                i
                for i in items[h.continuation : h.end]
                if i.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
            ]
            if h.raising or h.swapped or not tail or len(normal_positions) < len(tail):
                break
            suffix = next(
                (
                    normal_positions[i : i + len(tail)]
                    for i in range(len(normal_positions) - len(tail) + 1)
                    if [
                        signature(items[j]) for j in normal_positions[i : i + len(tail)]
                    ]
                    == [signature(item) for item in tail]
                ),
                None,
            )
            if suffix is None:
                break
            joins.add(suffix[0])
        else:
            if len(joins) == 1:
                join = joins.pop()
                if not any(
                    item.jump_target is not None
                    and items[start].offset < item.jump_target < items[join].offset
                    for item in items[:start]
                ):
                    source = ["try:\n" + block(render(items, start, stop))]
                    source.extend(
                        h.heading + "\n" + block(render(masked, h.render_start, h.pop))
                        for h in handlers
                    )
                    earlier = [i for i in normal_positions if i < join]
                    otherwise_end = join
                    if len(earlier) >= len(tail) and [
                        signature(items[i]) for i in earlier[-len(tail) :]
                    ] == [signature(i) for i in tail]:
                        otherwise_end = earlier[-len(tail)]
                    otherwise = render(items, stop, otherwise_end)
                    if otherwise:
                        source.append("else:\n" + block(otherwise))
                    projected = list(items)
                    for i in [*range(start, join), *range(first, len(items))]:
                        projected[i] = replace(
                            projected[i],
                            opname="NOP",
                            arg=None,
                            argval=None,
                            jump_target=None,
                        )
                    projected[start] = replace(
                        projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
                    )
                    return tuple(projected)
    source = ["try:\n" + block(render(items, start, stop))]
    source.extend(
        h.heading + "\n" + block(render(masked, h.render_start, h.end))
        for h in handlers
    )
    projected = list(items)
    for index in list(range(start, stop)) + list(range(first, len(items))):
        projected[index] = replace(
            projected[index], opname="NOP", arg=None, argval=None, jump_target=None
        )
    projected[start] = replace(
        projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
    )
    return tuple(projected)


def project_disjoint_terminal_handlers(items, entries, render):
    """Keep the normal CFG while replacing independent cold handlers."""
    primary = sorted(
        (edge for edge in entries if not edge.lasti), key=lambda e: e.start
    )
    secondary = [edge for edge in entries if edge.lasti]
    if (
        len(primary) < 2
        or len({edge.target for edge in primary}) != len(primary)
        or any(edge.depth != 0 for edge in primary)
        or any(edge.depth != 1 for edge in secondary)
    ):
        return None
    normal_end = min(edge.target for edge in primary)
    if any(edge.end > normal_end for edge in primary) or any(
        left.end > right.start for left, right in zip(primary, primary[1:])
    ):
        return None
    offsets = {item.offset: index for index, item in enumerate(items)}
    end = offsets[normal_end]
    if items[end - 1].opname not in {"RETURN_VALUE", "RETURN_CONST", "RAISE_VARARGS"}:
        return None
    # There is no normal predecessor into the cold suffix. A protected
    # statement may be entered at its start, but cannot have a second entry.
    targets = {item.jump_target for item in items[:end] if item.jump_target is not None}
    if any(target >= normal_end for target in targets):
        return None
    projected = list(items[:end])
    consumed_edges = 0
    cursor = end
    for region in sorted(primary, key=lambda e: e.target):
        start, stop, first = (
            offsets[v] for v in (region.start, region.end, region.target)
        )
        if (
            not start < stop
            or first != cursor
            or items[first].opname != "PUSH_EXC_INFO"
            or any(region.start < target < region.end for target in targets)
            or any(item.jump_target is not None for item in items[start:stop])
        ):
            return None
        edge = next((e for e in secondary if e.start == region.target), None)
        if edge is None:
            return None
        cleanup = offsets[edge.target]
        cursor = cleanup + 3
        if not first < cleanup or [
            (i.opname, i.arg) for i in items[cleanup:cursor]
        ] != [
            ("COPY", 3),
            ("POP_EXCEPT", None),
            ("RERAISE", 1),
        ]:
            return None
        unwind = [
            (e.start, e.end, e.target, e.depth, e.lasti)
            for e in secondary
            if region.target <= e.start < items[cleanup].offset
        ]
        handlers, masked, expected = _parse_handlers(
            items, offsets, first, cleanup, render
        )
        if _merged(unwind, items) != expected or not all(
            h.raising or masked[h.end - 1].opname in {"RETURN_VALUE", "RETURN_CONST"}
            for h in handlers
        ):
            return None
        consumed_edges += len(unwind)
        source = ["try:\n" + block(render(items, start, stop))]
        source.extend(
            h.heading + "\n" + block(render(masked, h.render_start, h.end))
            for h in handlers
        )
        for index in range(start, stop):
            projected[index] = replace(
                projected[index], opname="NOP", arg=None, argval=None, jump_target=None
            )
        projected[start] = replace(
            projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
        )
    if cursor != len(items) or consumed_edges != len(secondary):
        return None
    return tuple(projected)
