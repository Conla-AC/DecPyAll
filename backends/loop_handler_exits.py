"""Recover exception-handler breaks with compiler-duplicated post-loop tails."""

from dataclasses import replace

from pydecall.backends.exception_common import block, signature
from pydecall.backends.exception_graph import _merged, _parse_handlers


def project_loop_break_handler(items, entries, render):
    primary = [e for e in entries if not e.lasti]
    secondary = [e for e in entries if e.lasti]
    if (
        len(primary) != 1
        or primary[0].depth != 0
        or any(e.depth != 1 for e in secondary)
    ):
        return None
    offsets = {item.offset: i for i, item in enumerate(items)}
    start, stop, first = (
        offsets[v] for v in (primary[0].start, primary[0].end, primary[0].target)
    )
    if not any(
        i.opname == "JUMP_BACKWARD"
        and i.jump_target is not None
        and i.jump_target <= items[start].offset
        for i in items[stop:first]
    ):
        return None
    cleanup = len(items) - 3
    if [(i.opname, i.arg) for i in items[cleanup:]] != [
        ("COPY", 3),
        ("POP_EXCEPT", None),
        ("RERAISE", 1),
    ]:
        return None
    handlers, masked, expected = _parse_handlers(items, offsets, first, cleanup, render)
    if (
        _merged(
            [(e.start, e.end, e.target, e.depth, e.lasti) for e in secondary], items
        )
        != expected
    ):
        return None
    padding = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
    joins, bodies = set(), []
    for handler in handlers:
        if handler.raising or handler.swapped:
            return None
        tail = [
            i
            for i in items[handler.continuation : handler.end]
            if i.opname not in padding
        ]
        normal = [i for i in range(stop, first) if items[i].opname not in padding]
        if (
            not tail
            or tail[-1].opname not in {"RETURN_VALUE", "RETURN_CONST", "RAISE_VARARGS"}
            or any(i.jump_target is not None for i in tail)
        ):
            return None
        if len(normal) < len(tail):
            return None
        matched = normal[-len(tail) :]
        if [signature(items[i]) for i in matched] != [signature(i) for i in tail]:
            return None
        join = matched[0]
        heads = {
            i.jump_target
            for i in items[stop:join]
            if i.opname == "JUMP_BACKWARD"
            and i.jump_target is not None
            and i.jump_target <= items[start].offset
        }
        if not heads or not any(
            i.opname.startswith("POP_JUMP") and i.jump_target == items[join].offset
            for i in items[offsets[max(heads)] : join]
        ):
            return None
        joins.add(join)
        bodies.append(
            handler.heading
            + "\n"
            + block(render(masked, handler.render_start, handler.pop) + ["break"])
        )
    if len(joins) != 1:
        return None
    source = ["try:\n" + block(render(items, start, stop)), *bodies]
    projected = list(items)
    for i in [*range(start, stop), *range(first, len(items))]:
        projected[i] = replace(
            projected[i], opname="NOP", arg=None, argval=None, jump_target=None
        )
    projected[start] = replace(
        projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
    )
    return tuple(projected)


def project_loop_jump_handler(items, entries, render):
    """Keep a handler break inside a proven enclosing constant loop."""
    primary = [e for e in entries if not e.lasti]
    secondary = [e for e in entries if e.lasti]
    if (
        len(primary) != 1
        or primary[0].depth != 0
        or any(e.depth != 1 for e in secondary)
    ):
        return None
    offsets = {item.offset: i for i, item in enumerate(items)}
    start, stop, first = (
        offsets[v] for v in (primary[0].start, primary[0].end, primary[0].target)
    )
    if not secondary:
        return None
    cleanup = offsets[max(e.target for e in secondary)]
    finish = cleanup + 3
    if [(i.opname, i.arg) for i in items[cleanup:finish]] != [
        ("COPY", 3),
        ("POP_EXCEPT", None),
        ("RERAISE", 1),
    ]:
        return None
    handlers, masked, expected = _parse_handlers(items, offsets, first, cleanup, render)
    if (
        _merged(
            [(e.start, e.end, e.target, e.depth, e.lasti) for e in secondary], items
        )
        != expected
    ):
        return None
    if len(handlers) != 1:
        return None
    handler = handlers[0]
    if handler.raising or handler.swapped:
        return None
    tail = [
        i
        for i in items[handler.continuation : handler.end]
        if i.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
    ]
    if len(tail) != 1 or tail[0].opname not in {"JUMP_BACKWARD", "JUMP_FORWARD"}:
        return None
    join = offsets.get(tail[0].jump_target)
    if join is None or not (stop < join < first or join == finish):
        return None
    out_of_line = join == finish
    latch = (first if out_of_line else join) - 1
    while latch > stop and items[latch].opname in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}:
        latch -= 1
    edge = items[latch]
    head = offsets.get(edge.jump_target)
    if (
        edge.opname != "JUMP_BACKWARD"
        or head is None
        or not head < start < stop < latch
    ):
        return None
    if out_of_line:
        # Cold code holds the handler and its trailer between the latch and
        # the shared post-loop continuation. Only the handler may enter it.
        cold = {i.offset for i in items[first:finish]}
        if any(i.jump_target in cold for i in items[:first] + items[finish:]):
            return None
    elif (
        finish != len(items)
        or not any(
            i.opname == "JUMP_FORWARD" and i.jump_target == items[join].offset
            for i in items[head:latch]
        )
        or items[stop].opname != "JUMP_FORWARD"
        or not stop < offsets.get(items[stop].jump_target, -1) <= latch
    ):
        return None
    source = [
        "try:\n" + block(render(items, start, stop)),
        handler.heading
        + "\n"
        + block(render(masked, handler.render_start, handler.pop) + ["break"]),
    ]
    projected = list(items)
    for i in [*range(start, stop), *range(first, finish)]:
        projected[i] = replace(
            projected[i], opname="NOP", arg=None, argval=None, jump_target=None
        )
    projected[start] = replace(
        projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
    )
    return tuple(projected)
