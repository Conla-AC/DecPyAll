"""Recognize an inner handler chain sharing one normal finalizer copy."""

from pydecall.backends.exception_common import JUMPS, block
from pydecall.backends.exception_graph import _merged, _parse_handlers
from pydecall.backends.finally_regions import _normal_boundary, _parts


def render_shared_join(items, region, edges, first, cleanup, handler, end, render):
    offsets = {item.offset: i for i, item in enumerate(items)}
    start, stop = offsets[region.start], offsets[region.end]
    join = cleanup + 3
    if (
        stop + 1 != first
        or items[stop].opname not in JUMPS
        or items[stop].jump_target != items[join].offset
    ):
        return None
    handlers, masked, expected_edges = _parse_handlers(
        items, offsets, first, cleanup, render
    )
    if (
        _merged([(e.start, e.end, e.target, e.depth, e.lasti) for e in edges], items)
        != expected_edges
    ):
        raise ValueError("Shared-finalizer cleanup graph differs")
    for part in handlers:
        tail = items[part.continuation : part.end]
        if (
            len(tail) != 1
            or tail[0].opname not in JUMPS
            or tail[0].jump_target != items[join].offset
        ):
            raise ValueError("Handler does not join the common finalizer")
    finalizer = items[handler + 1 : end - 1]
    if any(i.jump_target is not None for i in finalizer):
        raise ValueError("Shared branching finalizer not modeled")
    expected = [key for item in finalizer for key in _parts(item)]
    boundary, _ = _normal_boundary(items, join, handler, expected)
    if (
        boundary + 1 != handler
        or end + 3 >= len(items)
        or items[boundary].opname not in JUMPS
        or items[boundary].jump_target != items[end + 3].offset
    ):
        raise ValueError("Finalizer does not continue after its unwind trailer")
    result = render(items, 0, start)
    result.append("try:\n" + block(render(items, start, stop)))
    for part in handlers:
        result.append(
            part.heading + "\n" + block(render(masked, part.render_start, part.pop))
        )
    result.append("finally:\n" + block(render(items, handler + 1, end - 1)))
    return result + render(items, end + 3, len(items))
