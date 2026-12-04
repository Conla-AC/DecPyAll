"""Recognize a flat handler chain enclosed by a nonsuppressing finalizer."""

from dataclasses import replace

from pydecall.backends.exception_common import block
from pydecall.backends.exception_graph import _parse_handlers, render_handler_graph
from pydecall.backends.finally_regions import _normal_boundary, _parts
from pydecall.core.errors import DecompilationError


def render_mixed_region(instructions, entries, render):
    """Keep inner handler proof separate from the enclosing unwind proof."""
    offsets = {item.offset: i for i, item in enumerate(instructions)}
    primary = [e for e in entries if e.depth == 0 and not e.lasti]
    targets = sorted({e.target for e in primary})
    try:
        if len(targets) != 2:
            raise ValueError("Expected one inner matcher and one outer finalizer")
        inner_target, outer_target = targets
        inner = [e for e in primary if e.target == inner_target]
        outer = [e for e in primary if e.target == outer_target]
        if len(inner) != 1:
            raise ValueError("Inner protected region is fragmented")
        region = inner[0]
        first, stop, handler = (
            offsets[v] for v in (inner_target, region.end, outer_target)
        )
        inner_edges = [
            e
            for e in entries
            if e.depth == 1 and e.lasti and inner_target <= e.start < outer_target
        ]
        cleanups = {e.target for e in inner_edges}
        if not cleanups:
            raise ValueError("Missing inner cleanup graph")
        cleanup = offsets[max(cleanups)]
        if cleanup + 3 > handler:
            raise ValueError("Inner unwind trailer overlaps finalizer")
        expected_outer = {
            (
                instructions[cleanup].offset,
                instructions[cleanup + 2].offset + instructions[cleanup + 2].size,
            )
        }
        else_edges = [
            e for e in outer if e.start == region.end and e.end <= inner_target
        ]
        if len(else_edges) > 1:
            raise ValueError("Else protection is fragmented")
        normal_start = stop
        if else_edges:
            else_edge = else_edges[0]
            expected_outer.add((else_edge.start, else_edge.end))
            normal_start = offsets[else_edge.end]
        handlers, _, _ = _parse_handlers(instructions, offsets, first, cleanup, render)
        returning = []
        for item in handlers:
            jump = item.continuation
            if instructions[jump].opname not in {
                "JUMP_BACKWARD",
                "JUMP_FORWARD",
                "JUMP_BACKWARD_NO_INTERRUPT",
            }:
                returning.append(item)
                expected_outer.add(
                    (instructions[item.pop].offset, instructions[jump].offset)
                )
                continue
            expected_outer.add(
                (instructions[item.pop].offset, instructions[jump + 1].offset)
            )
        if {(e.start, e.end) for e in outer} != expected_outer:
            raise ValueError("Outer finalizer protection intervals differ")
        remaining = [e for e in entries if e not in inner + outer + inner_edges]
        if len(remaining) != 1:
            raise ValueError("Unexpected mixed exception edge")
        edge = remaining[0]
        end = offsets[edge.target]
        if (
            edge.start != outer_target
            or edge.end != edge.target
            or edge.depth != 1
            or not edge.lasti
            or instructions[handler].opname != "PUSH_EXC_INFO"
            or [(i.opname, i.arg) for i in instructions[end - 1 : end + 3]]
            != [("RERAISE", 0), ("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]
        ):
            raise ValueError("Outer unwind trailer is not canonical")
        expected = [
            key for item in instructions[handler + 1 : end - 1] for key in _parts(item)
        ]
        if cleanup + 3 < handler:
            from pydecall.backends.mixed_shared_join import render_shared_join

            shared = render_shared_join(
                instructions, region, inner_edges, first, cleanup, handler, end, render
            )
            if shared is not None:
                return shared
            from pydecall.backends.mixed_continuations import render_external_join

            return render_external_join(
                instructions, region, inner_edges, first, cleanup, handler, end, render
            )
        while normal_start < first and instructions[normal_start].opname in {
            "NOP",
            "NOT_TAKEN",
            "EXTENDED_ARG",
        }:
            normal_start += 1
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

        def cleanup_view(begin, finish):
            if not branched:
                boundary, projected = _normal_boundary(
                    instructions, begin, finish, expected
                )
                return projected, boundary
            limits = graph.starts[begin], graph.starts[finish]
            exits = graph.corresponding_exits(
                graph.starts[begin],
                graph.starts[handler + 1],
                limits,
                (graph.starts[handler + 1], graph.starts[end]),
            )
            for cursor in exits[1:]:
                graph.equivalent_continuations(exits[0], cursor, limits)
            projected, boundary, _ = graph.continuation_view(
                exits[0], limits, whole_region=True
            )
            return projected, boundary

        def return_shape(items, begin, finish):
            active = [
                item.opname
                for item in items[begin:finish]
                if item.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
            ]
            return active in (["RETURN_VALUE"], ["RETURN_CONST"]) or (
                len(active) == 2
                and active[0]
                in {"LOAD_CONST", "LOAD_SMALL_INT", "LOAD_COMMON_CONSTANT"}
                and active[1] == "RETURN_VALUE"
            )

        view, continuation = cleanup_view(normal_start, first)
        held_return = return_shape(view, continuation, first)
        if returning:
            if held_return and len(returning) != len(handlers):
                raise ValueError("Mixed handler return and join exits not modeled")
            masked = list(view)

            def strip_cleanup(begin, finish):
                actual = begin
                while actual < finish and instructions[actual].opname in {
                    "NOP",
                    "NOT_TAKEN",
                    "EXTENDED_ARG",
                }:
                    actual += 1
                projected, boundary = cleanup_view(actual, finish)
                if not return_shape(projected, boundary, finish):
                    raise ValueError("Finalizer continuation is not a held return")
                for index in range(begin, finish):
                    masked[index] = projected[index]
                for index in range(begin, boundary):
                    masked[index] = replace(masked[index], opname="NOP")
                masked[boundary] = projected[boundary]

            if held_return:
                strip_cleanup(normal_start, first)
            for item in returning:
                strip_cleanup(item.continuation, item.end)
            view = tuple(masked)

        def inner_render(items, begin, finish, **kwargs):
            if (
                held_return
                and else_edges
                and begin == offsets[region.start]
                and finish == first
                and not kwargs
            ):
                return render(items, begin, stop)
            if (
                not held_return
                and begin <= normal_start
                and finish == first
                and not kwargs
                and all(
                    item.opname in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
                    for item in items[begin:normal_start]
                )
            ):
                return []
            return render(items, begin, finish, **kwargs)

        result = render_handler_graph(
            view[:handler],
            tuple(inner + inner_edges),
            inner_render,
            held_return=held_return,
        )
        if held_return and else_edges:
            result.append("else:\n" + block(render(view, stop, first)))
        result.append("finally:\n" + block(finalizer))
        return result if held_return else result + render(view, continuation, first)
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Mixed exception region not implemented: {exc}"
        ) from exc
