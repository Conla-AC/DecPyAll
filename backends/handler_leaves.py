"""Project a single terminal-handler region before rendering enclosing control flow."""

from dataclasses import replace

from pydecall.backends.exception_common import block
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
    if not all(
        h.raising
        or (loop_terminal or conditional_terminal)
        and masked[h.end - 1].opname in {"RETURN_VALUE", "RETURN_CONST"}
        for h in handlers
    ):
        return None
    actual = _merged(
        [(e.start, e.end, e.target, e.depth, e.lasti) for e in secondary], items
    )
    if actual != expected:
        return None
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
