"""Recover a verified typed-except region from actual exception-table boundaries."""

import dis
from dataclasses import replace

from pydecall.backends.exception_common import JUMPS as _JUMPS
from pydecall.backends.exception_common import block as _block
from pydecall.backends.exception_common import signature as _signature
from pydecall.core.errors import DecompilationError


def _coalesce_iterator_latch(items, entries):
    """Recognize one try split at an iterator latch or a compiler marker."""
    primary = [e for e in entries if not e.lasti]
    if len(primary) != 2:
        return entries
    left, right = sorted(primary, key=lambda e: e.start)
    if (
        left.depth != 0
        or right.depth != 0
        or left.target != right.target
        or not left.end < right.start < right.end <= left.target
    ):
        return entries
    gap = [
        i
        for i in items
        if left.end <= i.offset < right.start
        and i.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
    ]
    if not gap:
        markers = [i for i in items if left.end <= i.offset < right.start]
        if (
            len(markers) == 1
            and markers[0].opname == "NOT_TAKEN"
            and markers[0].offset + markers[0].size == right.start
            and not any(
                e is not left
                and e is not right
                and e.start < right.start
                and left.end < e.end
                for e in entries
            )
        ):
            return tuple(e for e in entries if e not in primary) + (
                left._replace(end=right.end),
            )
        return entries
    if len(gap) == 2:
        branch = gap.pop(0)
        if (
            not branch.opname.startswith("POP_JUMP")
            or branch.jump_target != right.start
        ):
            return entries
    if len(gap) != 1 or gap[0].opname != "JUMP_BACKWARD" or gap[0].jump_target is None:
        return entries
    target = gap[0].jump_target
    iterator = next((i for i in items if i.offset == target), None)
    if (
        iterator is None
        or iterator.opname != "FOR_ITER"
        or not left.start <= target < left.end
        or iterator.jump_target is None
        or not right.start < iterator.jump_target < right.end
    ):
        return entries
    if any(
        e is not left and e is not right and e.start < right.start and left.end < e.end
        for e in entries
    ):
        return entries
    return tuple(e for e in entries if e not in primary) + (
        left._replace(end=right.end),
    )


def render_exception_region(instructions, entries, render):
    """Use the canonical fast path or a validated flat handler-chain graph.

    Bounded nested and independent regions are reduced to proven leaves.
    All synthesized source requires exact exception-table recompilation.
    """
    # Completed projections can leave a cold suffix after the final live
    # cleanup trailer. Trim only overwritten instructions with no remaining
    # normal or exceptional references into that suffix.
    end = len(instructions)
    while (
        end
        and instructions[end - 1].opname == "NOP"
        and instructions[end - 1].opcode != dis.opmap["NOP"]
    ):
        end -= 1
    if 0 < end < len(instructions):
        boundary = instructions[end].offset
        if all(
            max(edge.start, edge.end, edge.target) < boundary for edge in entries
        ) and all(
            item.jump_target is None or item.jump_target < boundary
            for item in instructions[:end]
        ):
            instructions = instructions[:end]
    entries = _coalesce_iterator_latch(instructions, entries)
    from pydecall.backends.nested_returns import render_nested_return_handlers

    nested_returns = render_nested_return_handlers(instructions, entries, render)
    if nested_returns is not None:
        return nested_returns
    from pydecall.backends.finally_leaves import project_disjoint_finalizer

    finalizer = project_disjoint_finalizer(instructions, entries, render)
    if finalizer is not None:
        projected, remaining = finalizer
        return render_exception_region(projected, remaining, render)
    if any(item.opname == "LOAD_FAST_AND_CLEAR" for item in instructions):
        from pydecall.backends.comprehension_regions import project_comprehension_leaf

        leaf = project_comprehension_leaf(instructions, entries, render)
        if leaf is not None:
            projected, remaining = leaf
            return (
                render_exception_region(projected, remaining, render)
                if remaining
                else render(projected, 0, len(projected))
            )
    if any(item.opname == "WITH_EXCEPT_START" for item in instructions):
        from pydecall.backends.context_handlers import project_context_handler

        handler = project_context_handler(instructions, entries, render)
        if handler is not None:
            projected, remaining = handler
            return render_exception_region(projected, remaining, render)
        from pydecall.backends.context_composition import project_context_leaf
        from pydecall.backends.with_regions import render_with_region

        leaf = project_context_leaf(instructions, entries, render)
        if leaf is not None:
            projected, remaining = leaf
            return (
                render_exception_region(projected, remaining, render)
                if remaining
                else render(projected, 0, len(projected))
            )
        return render_with_region(instructions, entries, render)
    if any(item.opname == "LOAD_FAST_AND_CLEAR" for item in instructions):
        from pydecall.backends.comprehension_regions import (
            render_container_comprehension,
        )

        return render_container_comprehension(instructions, entries, render)
    from pydecall.backends.protected_handlers import project_protected_handler

    protected = project_protected_handler(instructions, entries, render)
    if protected is not None:
        projected, remaining = protected
        return render_exception_region(projected, remaining, render)
    from pydecall.backends.finally_regions import project_guarded_finally

    guarded = project_guarded_finally(instructions, entries, render)
    if guarded is not None:
        return render(guarded, 0, len(guarded))
    checks = [
        index
        for index, item in enumerate(instructions)
        if item.opname == "CHECK_EXC_MATCH"
    ]
    offsets = {item.offset: index for index, item in enumerate(instructions)}
    from pydecall.backends.loop_handler_exits import project_loop_jump_handler

    try:
        projected = project_loop_jump_handler(instructions, entries, render)
    except (ValueError, KeyError, IndexError, DecompilationError):
        projected = None
    if projected is not None:
        return render(projected, 0, len(projected))
    from pydecall.backends.loop_handler_exits import project_loop_break_handler

    try:
        projected = project_loop_break_handler(instructions, entries, render)
    except (ValueError, KeyError, IndexError, DecompilationError):
        projected = None
    if projected is not None:
        return render(projected, 0, len(projected))
    from pydecall.backends.post_handler_regions import project_post_handler_join

    try:
        joined = project_post_handler_join(instructions, entries, render)
    except (ValueError, KeyError, IndexError, DecompilationError):
        joined = None
    if joined is not None:
        return render(joined, 0, len(joined))
    from pydecall.backends.exception_topology import classify_exception_topology

    topology = classify_exception_topology(instructions, entries)
    if any(e.depth > 0 and not e.lasti for e in entries):
        from pydecall.backends.nested_handlers import project_active_handler_leaf

        nested = project_active_handler_leaf(instructions, entries, render)
        if nested is not None:
            projected, remaining = nested
            return render_exception_region(projected, remaining, render)
    if 0 in topology.protected_depths and len(topology.protected_depths) > 1:
        from pydecall.backends.loop_exceptions import compose_loop_handlers

        return compose_loop_handlers(instructions, entries, render)
    if topology.protected_depths in {(1,), (2,)}:
        from pydecall.backends.loop_exceptions import render_loop_handler

        return render_loop_handler(instructions, entries, render)
    if topology.protected_depths != (0,):
        raise DecompilationError(
            "Protected exception stack depths not implemented: "
            f"{topology.protected_depths}"
        )
    if len({e.target for e in entries if not e.lasti}) == 1:
        from pydecall.backends.handler_leaves import project_terminal_handler

        try:
            leaf = project_terminal_handler(instructions, entries, render)
        except (ValueError, KeyError, IndexError, DecompilationError):
            leaf = None
        if leaf is not None:
            return render(leaf, 0, len(leaf))
    else:
        from pydecall.backends.handler_leaves import project_disjoint_terminal_handlers

        try:
            leaf = project_disjoint_terminal_handlers(instructions, entries, render)
        except (ValueError, KeyError, IndexError, DecompilationError):
            leaf = None
        if leaf is not None:
            return render(leaf, 0, len(leaf))
    if len(topology.typed_targets) > 1:
        if topology.unwind_targets:
            raise DecompilationError(
                "Mixed multi-handler/finalizer composition not modeled"
            )
        from pydecall.backends.adjacent_exceptions import render_adjacent_handlers

        return render_adjacent_handlers(instructions, entries, render)
    if checks and len({e.target for e in entries if e.depth == 0 and not e.lasti}) > 1:
        from pydecall.backends.mixed_regions import render_mixed_region

        return render_mixed_region(instructions, entries, render)
    if len(entries) > 2 and not checks:
        from pydecall.backends.finally_tree import render_finally_tree

        return render_finally_tree(instructions, entries, render)
    if len(entries) == 2 and not checks:
        cursor = len(instructions) - 4
        while cursor >= 0 and instructions[cursor].opname in {
            "NOP",
            "NOT_TAKEN",
            "EXTENDED_ARG",
        }:
            cursor -= 1
        if cursor >= 0 and (instructions[cursor].opname, instructions[cursor].arg) == (
            "RERAISE",
            0,
        ):
            from pydecall.backends.finally_regions import render_finally_region

            return render_finally_region(instructions, entries, render)
    canonical = len(entries) == 3 and len(checks) == 1
    if canonical:
        branch = instructions[checks[0] + 1]
        target = offsets.get(branch.jump_target)
        canonical = target is not None and instructions[target].opname == "RERAISE"
        binding = checks[0] + 2
        if instructions[binding].opname == "NOT_TAKEN":
            binding += 1
        canonical = canonical and instructions[binding].opname == "POP_TOP"
    if not canonical:
        from pydecall.backends.exception_graph import render_handler_graph

        return render_handler_graph(instructions, entries, render)
    primary = [entry for entry in entries if entry.depth == 0 and not entry.lasti]
    cleanup_edges = [entry for entry in entries if entry.depth == 1 and entry.lasti]
    if len(primary) != 1 or len(cleanup_edges) != 2:
        raise DecompilationError("Exception region stack-depth graph not implemented")
    primary = primary[0]
    offsets = {item.offset: index for index, item in enumerate(instructions)}
    try:
        start, stop, handler = (
            offsets[value] for value in (primary.start, primary.end, primary.target)
        )
        cleanup_targets = {entry.target for entry in cleanup_edges}
        if len(cleanup_targets) != 1:
            raise ValueError("Cleanup handlers differ")
        cleanup = offsets[next(iter(cleanup_targets))]
        if (
            not start < stop <= handler < cleanup
            or instructions[handler].opname != "PUSH_EXC_INFO"
            or [(item.opname, item.arg) for item in instructions[cleanup:]]
            != [("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]
        ):
            raise ValueError("Cleanup shape is not canonical")
        checks = [
            index
            for index in range(handler + 1, cleanup)
            if instructions[index].opname == "CHECK_EXC_MATCH"
        ]
        if len(checks) != 1:
            raise ValueError("Expected one typed exception matcher")
        check = checks[0]
        branch = instructions[check + 1]
        if branch.opname != "POP_JUMP_IF_FALSE":
            raise ValueError("Exception matching branch not implemented")
        unmatched = offsets[branch.jump_target]
        if (
            unmatched + 1 != cleanup
            or instructions[unmatched].opname != "RERAISE"
            or instructions[unmatched].arg != 0
        ):
            raise ValueError("Unmatched exception is not reraised")
        binding = check + 2
        if instructions[binding].opname == "NOT_TAKEN":
            binding += 1
        if instructions[binding].opname != "POP_TOP":
            raise ValueError("Exception alias cleanup not implemented")
        body_start = binding + 1
        pops = [
            index
            for index in range(body_start, unmatched)
            if instructions[index].opname == "POP_EXCEPT"
        ]
        if len(pops) != 1:
            raise ValueError("Expected exactly one normal exception cleanup")
        pop = pops[0]
        expected_edges = {
            (instructions[handler].offset, instructions[pop].offset),
            (instructions[unmatched].offset, instructions[cleanup].offset),
        }
        if {(edge.start, edge.end) for edge in cleanup_edges} != expected_edges:
            raise ValueError("Exception cleanup intervals differ")

        type_source = render(instructions, handler + 1, check, expression=True)[0]
        normal_tail = tuple(
            item
            for item in instructions[stop:handler]
            if item.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        )
        handled_tail = tuple(
            item
            for item in instructions[pop + 1 : unmatched]
            if item.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        )
        prefix = render(instructions, 0, start)
        outside = []
        otherwise = []
        masked = list(instructions)
        masked[pop] = replace(masked[pop], opname="NOP")

        if (
            stop == handler
            and instructions[stop - 1].opname == "JUMP_BACKWARD"
            and instructions[start].offset
            <= instructions[stop - 1].jump_target
            < instructions[stop - 1].offset
            and handled_tail
            and handled_tail[-1].opname in {"RETURN_VALUE", "RETURN_CONST"}
            and all(item.jump_target is None for item in handled_tail)
        ):
            return prefix + [
                "try:\n" + _block(render(instructions, start, stop)),
                f"except {type_source}:\n"
                + _block(render(tuple(masked), body_start, unmatched)),
            ]

        conditional_return = (
            len(normal_tail) == 2
            and normal_tail[0].opname == "RETURN_VALUE"
            and normal_tail[1].opname == "RETURN_CONST"
            and normal_tail[1].argval is None
        )
        conditional_return = conditional_return or (
            len(normal_tail) == 3
            and normal_tail[0].opname == "RETURN_VALUE"
            and normal_tail[1].opname in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
            and normal_tail[1].argval is None
            and normal_tail[2].opname == "RETURN_VALUE"
        )
        if conditional_return or (
            len(normal_tail) == 1 and normal_tail[0].opname == "RETURN_VALUE"
        ):
            tried = render(instructions, start, handler)
            swapped_return = pop > body_start and (
                instructions[pop - 1].opname,
                instructions[pop - 1].arg,
            ) == ("SWAP", 2)
            if swapped_return:
                masked[pop - 1] = replace(masked[pop - 1], opname="NOP")
            if swapped_return or body_start == pop:
                handled = render(tuple(masked), body_start, unmatched)
            else:
                handled = render(instructions, body_start, pop)
                outside = render(instructions, pop + 1, unmatched)
        else:
            if (
                normal_tail
                and handled_tail
                and normal_tail[-1].opname
                in {"RETURN_VALUE", "RETURN_CONST", "RAISE_VARARGS"}
                and handled_tail[-1].opname in {"RETURN_VALUE", "RETURN_CONST"}
                and all(
                    item.jump_target is None
                    or stop <= offsets.get(item.jump_target, -1) < handler
                    for item in normal_tail
                )
                and all(item.jump_target is None for item in handled_tail)
            ):
                tried = render(instructions, start, stop)
                if pop > body_start and (
                    instructions[pop - 1].opname,
                    instructions[pop - 1].arg,
                ) == ("SWAP", 2):
                    masked[pop - 1] = replace(masked[pop - 1], opname="NOP")
                    handled = render(tuple(masked), body_start, unmatched)
                    outside = []
                else:
                    handled = render(instructions, body_start, pop)
                    outside = render(instructions, pop + 1, unmatched)
                otherwise = render(instructions, stop, handler)
                return (
                    prefix
                    + [
                        "try:\n" + _block(tried),
                        f"except {type_source}:\n" + _block(handled),
                        "else:\n" + _block(otherwise),
                    ]
                    + outside
                )
            if len(handled_tail) == 1 and handled_tail[0].opname in _JUMPS:
                join = offsets[handled_tail[0].jump_target]
                if not stop <= join < handler:
                    raise ValueError("Exception continuation escapes normal path")
            else:
                signature = [_signature(item) for item in handled_tail]
                if not signature:
                    raise ValueError("No exception continuation to align")
                join = handler - len(signature)
                active = [
                    i
                    for i in range(stop, handler)
                    if instructions[i].opname
                    not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
                ]
                if signature and len(active) >= len(signature):
                    candidate = active[-len(signature) :]
                    if [_signature(instructions[i]) for i in candidate] == signature:
                        join = candidate[0]
                if (
                    join < stop
                    or [
                        _signature(item)
                        for item in instructions[join:handler]
                        if item.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
                    ]
                    != signature
                ):
                    raise ValueError("Duplicated exception continuation does not match")
            tried = render(instructions, start, stop)
            handled = render(instructions, body_start, pop)
            otherwise = render(instructions, stop, join)
            outside = render(instructions, join, handler)

        result = prefix + [
            "try:\n" + _block(tried),
            f"except {type_source}:\n" + _block(handled),
        ]
        if otherwise:
            result.append("else:\n" + _block(otherwise))
        return result + outside
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(f"Exception region not implemented: {exc}") from exc
