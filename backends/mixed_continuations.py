"""Prove a post-handler join distinct from the normal pending-return path."""

from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, block
from pydecall.backends.exception_graph import _merged, _parse_handlers
from pydecall.backends.finally_regions import _normal_boundary, _parts
from pydecall.core.compat import zip

_GAPS = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}


def render_external_join(
    instructions, region, inner_edges, first, cleanup, handler, end, render
):
    """Validate all inner cleanup edges, joins and each duplicated finalizer."""
    offsets = {item.offset: i for i, item in enumerate(instructions)}
    if [(i.opname, i.arg) for i in instructions[cleanup : cleanup + 3]] != [
        ("COPY", 3),
        ("POP_EXCEPT", None),
        ("RERAISE", 1),
    ]:
        raise ValueError("Inner unwind trailer is not canonical")
    start, stop = offsets[region.start], offsets[region.end]
    handlers, masked, expected_edges = _parse_handlers(
        instructions, offsets, first, cleanup, render
    )
    actual = _merged(
        [(e.start, e.end, e.target, e.depth, e.lasti) for e in inner_edges],
        instructions,
    )
    if actual != expected_edges:
        raise ValueError("External-join handler cleanup edges differ")
    expected = [
        key for item in instructions[handler + 1 : end - 1] for key in _parts(item)
    ]
    projected = list(masked)
    branched = any(
        item.jump_target is not None or (item.opname, item.arg) == ("RERAISE", 0)
        for item in instructions[handler + 1 : end - 1]
    )
    if branched:
        from pydecall.backends.finally_branches import _Graph, finalizer_source

        graph = _Graph(instructions, _parts)
        finalizer = finalizer_source(instructions, handler, end, render)
    else:
        finalizer = render(instructions, handler + 1, end - 1)

    def after_cleanup(begin, finish):
        while begin < finish and instructions[begin].opname in _GAPS:
            begin += 1
        if not branched:
            return _normal_boundary(instructions, begin, finish, expected)
        limits = graph.starts[begin], graph.starts[finish]
        exits = graph.corresponding_exits(
            graph.starts[begin],
            graph.starts[handler + 1],
            limits,
            (graph.starts[handler + 1], graph.starts[end]),
        )
        for cursor in exits[1:]:
            graph.equivalent_continuations(exits[0], cursor, limits)
        view, boundary, _ = graph.continuation_view(exits[0], limits, whole_region=True)
        return boundary, view

    def strip_return(begin, finish):
        boundary, view = after_cleanup(begin, finish)
        active = [
            item.opname for item in view[boundary:finish] if item.opname not in _GAPS
        ]
        direct = active in (["RETURN_VALUE"], ["RETURN_CONST"])
        constant = (
            len(active) == 2
            and active[0] in {"LOAD_CONST", "LOAD_SMALL_INT", "LOAD_COMMON_CONSTANT"}
            and active[1] == "RETURN_VALUE"
        )
        if not (direct or constant):
            raise ValueError("Normal or handled continuation is not a proven return")
        for index in range(begin, finish):
            projected[index] = view[index]
        for index in range(begin, boundary):
            projected[index] = replace(projected[index], opname="NOP")
        projected[boundary] = view[boundary]

    strip_return(stop, first)
    join = cleanup + 3
    outside, outside_view = after_cleanup(join, handler)
    bodies, joined = [], False
    for item in handlers:
        instruction = instructions[item.continuation]
        if instruction.opname in JUMPS:
            if (
                offsets[instruction.jump_target] != join
                or item.continuation + 1 != item.end
            ):
                raise ValueError("Handler join is not the shared cleanup entry")
            bodies.append(render(tuple(projected), item.render_start, item.pop))
            joined = True
        else:
            strip_return(item.continuation, item.end)
            bodies.append(render(tuple(projected), item.render_start, item.end))
    if not joined:
        raise ValueError("External cleanup has no joining handler")
    result = render(instructions, 0, start)
    result.append("try:\n" + block(render(tuple(projected), start, first)))
    result.extend(
        item.heading + "\n" + block(body)
        for item, body in zip(handlers, bodies, strict=True)
    )
    result.append("finally:\n" + block(finalizer))
    return result + render(outside_view, outside, handler)
