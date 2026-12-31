"""Project a flat handler graph whose normal paths join after unwind cleanup."""

from dataclasses import replace

from pydecall.backends.exception_common import block
from pydecall.backends.exception_graph import _merged, _parse_handlers


def project_post_handler_join(items, entries, render):
    primary = [edge for edge in entries if not edge.lasti]
    secondary = [edge for edge in entries if edge.lasti]
    if (
        len(primary) != 1
        or primary[0].depth != 0
        or not secondary
        or any(edge.depth != 1 for edge in secondary)
    ):
        return None
    offsets = {item.offset: index for index, item in enumerate(items)}
    region = primary[0]
    start, stop, first = (
        offsets[value] for value in (region.start, region.end, region.target)
    )
    cleanup = offsets[max(edge.target for edge in secondary)]
    if (
        not start < stop <= first < cleanup
        or items[first].opname != "PUSH_EXC_INFO"
        or [(item.opname, item.arg) for item in items[cleanup : cleanup + 3]]
        != [("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]
    ):
        return None
    padding = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
    normal = [item for item in items[stop:first] if item.opname not in padding]
    if len(normal) != 1 or normal[0].opname != "JUMP_FORWARD":
        return _project_inline_join(
            items, entries, render, offsets, start, stop, first, cleanup, secondary
        )
    join = offsets[normal[0].jump_target]
    if join < cleanup + 3 or any(
        item.opname not in padding for item in items[cleanup + 3 : join]
    ):
        return None
    handlers, masked, expected = _parse_handlers(items, offsets, first, cleanup, render)
    actual = _merged(
        [
            (edge.start, edge.end, edge.target, edge.depth, edge.lasti)
            for edge in secondary
        ],
        items,
    )
    if actual != expected:
        return None
    source = ["try:\n" + block(render(items, start, stop))]
    for handler in handlers:
        tail = [
            item
            for item in items[handler.continuation : handler.end]
            if item.opname not in padding
        ]
        if handler.raising or (
            tail
            and tail[-1].opname in {"RETURN_VALUE", "RETURN_CONST"}
            and all(item.jump_target is None for item in tail)
        ):
            source.append(
                handler.heading
                + "\n"
                + block(render(masked, handler.render_start, handler.end))
            )
            continue
        if (
            handler.swapped
            or len(tail) != 1
            or tail[0].opname != "JUMP_FORWARD"
            or offsets[tail[0].jump_target] != join
        ):
            return None
        source.append(
            handler.heading
            + "\n"
            + block(render(masked, handler.render_start, handler.pop))
        )
    projected = list(items)
    for index in range(start, join):
        projected[index] = replace(
            projected[index], opname="NOP", arg=None, argval=None, jump_target=None
        )
    projected[start] = replace(
        projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
    )
    return tuple(projected)


def _project_inline_join(
    items, entries, render, offsets, start, stop, first, cleanup, secondary
):
    """Recover an out-of-line handler returning to the normal instruction stream.

    A backwards encoded jump can still be a forward source continuation. Keep
    enclosing conditions and loops intact instead of rendering a truncated prefix.
    """
    handlers, masked, expected = _parse_handlers(items, offsets, first, cleanup, render)
    actual = _merged(
        [(e.start, e.end, e.target, e.depth, e.lasti) for e in secondary], items
    )
    if actual != expected:
        return None
    padding = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
    joins = set()
    bodies = []
    for handler in handlers:
        tail = [
            item
            for item in items[handler.continuation : handler.end]
            if item.opname not in padding
        ]
        if (
            handler.raising
            or handler.swapped
            or len(tail) != 1
            or tail[0].opname
            not in {"JUMP_FORWARD", "JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
        ):
            return None
        join = offsets.get(tail[0].jump_target)
        if join is None or not stop <= join < first:
            return None
        joins.add(join)
        bodies.append(
            handler.heading
            + "\n"
            + block(render(masked, handler.render_start, handler.pop))
        )
    if len(joins) != 1:
        return None
    join = joins.pop()
    source = ["try:\n" + block(render(items, start, stop)), *bodies]
    external_arm = any(
        stop < offsets.get(item.jump_target, -1) < join for item in items[:start]
    )
    normal_stop = stop
    while normal_stop < join and items[normal_stop].opname in padding:
        normal_stop += 1
    if external_arm and not (
        items[normal_stop].opname == "JUMP_FORWARD"
        and items[normal_stop].jump_target == items[join].offset
    ):
        return None
    # An enclosing if may enter its else arm between the normal jump and
    # the common continuation. That arm belongs to the enclosing graph.
    otherwise = [] if external_arm else render(items, stop, join)
    if otherwise:
        source.append("else:\n" + block(otherwise))
    projected = list(items)
    for index in [
        *range(start, stop if external_arm else join),
        *range(first, cleanup + 3),
    ]:
        projected[index] = replace(
            projected[index], opname="NOP", arg=None, argval=None, jump_target=None
        )
    projected[start] = replace(
        projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
    )
    return tuple(projected)
