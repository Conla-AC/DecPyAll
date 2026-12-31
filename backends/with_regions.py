"""Recover one context-manager region with exact synchronous or await cleanup."""

import sys
from bisect import bisect_left
from dataclasses import replace

from pydecall.backends.context_exits import (
    find_exit_clone,
    held_parent_exits,
    normal_exit_end,
    project_none_return_exit,
)
from pydecall.backends.exception_common import JUMPS, signature
from pydecall.backends.loop_bindings import loop_binding
from pydecall.backends.loop_regions import iterator_return_cleanup
from pydecall.core.compat import zip
from pydecall.core.errors import DecompilationError


def render_with_region(items, entries, render, *, project=False, preceding_handlers=()):
    if sys.version_info[:2] == (3, 11):
        from pydecall.backends.historical_with import render_historical_with

        return render_historical_with(items, entries, render, project=project)
    offsets = {item.offset: i for i, item in enumerate(items)}
    try:
        frames = [
            e
            for e in entries
            if e.target in offsets
            and items[offsets[e.target]].opname == "PUSH_EXC_INFO"
            and offsets[e.target] + 1 < len(items)
            and items[offsets[e.target] + 1].opname == "WITH_EXCEPT_START"
        ]
        if len(frames) > 1:
            ordered = sorted(frames, key=lambda e: e.start)
            if len({(e.target, e.depth, e.lasti) for e in ordered}) != 1:
                raise ValueError("Multiple context cleanup owners")
            heights = None
            incoming = {
                item.jump_target for item in items if item.jump_target is not None
            }
            positions = tuple(offsets)

            def safe_gap(item):
                nonlocal heights
                if item.opname in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}:
                    return True
                internal = (
                    ordered[0].start <= (item.jump_target or -1) < ordered[-1].end
                )
                if item.opname == "JUMP_BACKWARD":
                    return internal and item.stack_fallthrough == item.stack_taken == 0
                index = offsets[item.offset]
                compares_identity = item.opname in {
                    "POP_JUMP_IF_NONE",
                    "POP_JUMP_IF_NOT_NONE",
                }
                tests_bool = (
                    item.opname in {"POP_JUMP_IF_TRUE", "POP_JUMP_IF_FALSE"}
                    and index > 0
                    and items[index - 1].opname == "TO_BOOL"
                    and item.offset not in incoming
                )
                if not internal or not (compares_identity or tests_bool):
                    return False
                if heights is None:
                    from pydecall.backends.coroutine_regions import _normal_heights

                    begin = next(
                        i
                        for i, instruction in enumerate(items)
                        if instruction.opname == "RESUME" and instruction.arg == 0
                    )
                    heights = _normal_heights(items, offsets, begin, entries)
                depth = heights.get(index)
                return (
                    depth is not None
                    and depth - 1 >= ordered[0].depth
                    and item.stack_fallthrough == item.stack_taken == -1
                    and heights.get(offsets[item.jump_target]) == depth - 1
                    and heights.get(index + 1) == depth - 1
                )

            for left, right in zip(ordered, ordered[1:], strict=False):
                if left.end > right.start or any(
                    not safe_gap(item)
                    for item in items[
                        bisect_left(positions, left.end) : bisect_left(
                            positions, right.start
                        )
                    ]
                ):
                    raise ValueError("Context protection has executable gap")
            merged = ordered[0]._replace(end=ordered[-1].end)
            entries = tuple([merged] + [e for e in entries if e not in frames])
        if len(entries) != 2 or not all(e.lasti for e in entries):
            raise ValueError("Requires one context region and unwind cleanup")
        primary, secondary = sorted(entries, key=lambda e: e.start)
        depth = 2 if sys.version_info[:2] >= (3, 14) else 1
        if (
            primary.depth < depth
            or not project
            and primary.depth != depth
            or secondary.depth != primary.depth + 2
        ):
            raise ValueError("Context exit callable stack depth differs")
        start, stop, handler = (
            offsets[v] for v in (primary.start, primary.end, primary.target)
        )
        cleanup = offsets[secondary.target]
        if secondary.start != primary.target:
            raise ValueError("Context cleanup does not cover handler")
        padding = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        entry_stop = start
        cursor = start - 1
        while cursor >= 0 and items[cursor].opname in padding:
            cursor -= 1
        asynchronous = items[cursor].opname == "SOURCE_AWAIT"
        if asynchronous:
            if items[cursor].argval != 1:
                raise ValueError("Context entry await kind differs")
            entry_stop = cursor
        if depth == 1:
            anchor = entry_stop - 1
            expected_entry = "BEFORE_ASYNC_WITH" if asynchronous else "BEFORE_WITH"
            if items[anchor].opname != expected_entry:
                raise ValueError("Context entry differs")
        else:
            anchor = entry_stop - 6
            if [(i.opname, i.arg) for i in items[anchor:entry_stop]] != [
                ("COPY", 1),
                ("LOAD_SPECIAL", 3 if asynchronous else 1),
                ("SWAP", 2),
                ("SWAP", 3),
                ("LOAD_SPECIAL", 2 if asynchronous else 0),
                ("CALL", 0),
            ]:
                raise ValueError("Special-method context entry differs")
        if items[start].opname == "POP_TOP":
            alias, body, view = "", start + 1, items
        else:
            view, body, alias = loop_binding(items, start, stop)
        latch = stop
        while latch < handler and items[latch].opname in padding:
            latch += 1
        branch = stop - 1
        while branch >= body and items[branch].opname in padding:
            branch -= 1
        if (
            branch >= body
            and latch < handler - 1
            and items[latch].opname == "JUMP_BACKWARD"
            and items[latch].jump_target in offsets
            and body <= offsets[items[latch].jump_target] < stop
            and items[latch].stack_fallthrough == items[latch].stack_taken == 0
            and items[branch].opname.startswith("POP_JUMP")
            and items[branch].jump_target == items[latch + 1].offset
        ):
            # The normal with-exit can follow an unprotected loop latch.
            exit_end = normal_exit_end(
                items, latch + 1, depth, asynchronous=asynchronous
            )
            if exit_end <= handler:
                stop = latch + 1
        exit_start = stop
        while exit_start < handler and items[exit_start].opname in {
            "NOP",
            "NOT_TAKEN",
            "EXTENDED_ARG",
        }:
            exit_start += 1
        returning = items[exit_start].opname == "SWAP"
        if returning:
            swaps = [("SWAP", 3), ("SWAP", 2)] if depth == 2 else [("SWAP", 2)]
            if [
                (i.opname, i.arg) for i in items[exit_start : exit_start + len(swaps)]
            ] != swaps:
                raise ValueError("Held-return exit stack permutation differs")
            exit_start += len(swaps)
        normal = items[exit_start : exit_start + 4]
        if (
            len(normal) != 4
            or any(
                i.opname not in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
                or i.argval is not None
                for i in normal[:3]
            )
            or (normal[3].opname, normal[3].arg) != ("CALL", depth + 1)
        ):
            raise ValueError("Context normal exit invocation differs")
        outside = exit_start + 4
        if asynchronous:
            if items[outside].opname != "SOURCE_AWAIT" or items[outside].argval != 2:
                raise ValueError("Context normal exit await differs")
            outside += 1
            while items[outside].opname in padding:
                outside += 1
        if items[outside].opname != "POP_TOP":
            raise ValueError("Context normal exit result is not discarded")
        outside += 1
        parent_return = False
        parent_terminal = None
        iterator_return = None
        loop_clones = ()
        clone = None
        if returning:
            base = primary.depth - depth
            active_iterators = sum(
                item.opname == "FOR_ITER"
                and item.offset < items[outside].offset < item.jump_target
                for item in items[:outside]
            )
            base -= active_iterators * (2 if sys.version_info[:2] >= (3, 15) else 1)
            if project:
                iterator_return = iterator_return_cleanup(items, outside, handler)
            if iterator_return is not None:
                pass
            elif (
                project
                and base > 0
                and base % depth == 0
                and items[outside].opname != "RETURN_VALUE"
            ):
                parent_terminal = held_parent_exits(
                    items, outside, handler, depth, base // depth
                )
                parent_return = True
            else:
                if items[outside].opname != "RETURN_VALUE":
                    raise ValueError("Held return is not followed by a return")
                cursor = outside + 1
                while cursor < handler and items[cursor].opname in padding:
                    cursor += 1
                # A completed return can precede the cold handler of an
                # independent earlier try. Its original owner remains present
                # in the caller's exception graph and must not be erased as
                # a duplicate context exit.
                preceding_handler = project and any(
                    edge.target == items[cursor].offset
                    and edge.end <= items[anchor].offset
                    for edge in preceding_handlers
                )
                if cursor < handler and not preceding_handler:
                    after_clone = normal_exit_end(
                        items, cursor, depth, asynchronous=asynchronous
                    )
                    clone = (cursor, after_clone)
        if (
            items[handler].opname != "PUSH_EXC_INFO"
            or items[handler + 1].opname != "WITH_EXCEPT_START"
        ):
            raise ValueError("Context exception invocation differs")
        branch = handler + 2
        if asynchronous:
            if items[branch].opname != "SOURCE_AWAIT" or items[branch].argval != 2:
                raise ValueError("Context exceptional exit await differs")
            branch += 1
            while items[branch].opname in padding:
                branch += 1
        if items[branch].opname == "TO_BOOL":
            branch += 1
        if items[branch].opname != "POP_JUMP_IF_TRUE":
            raise ValueError("Suppression branch differs")
        suppress = offsets[items[branch].jump_target]
        failed = [i for i in items[branch + 1 : suppress] if i.opname != "NOT_TAKEN"]
        if [(i.opname, i.arg) for i in failed] != [("RERAISE", 2)]:
            raise ValueError("Context failure does not preserve exception")
        expected = ["POP_TOP", "POP_EXCEPT"] + ["POP_TOP"] * (depth + 1)
        if [i.opname for i in items[suppress : suppress + len(expected)]] != expected:
            raise ValueError("Suppression cleanup stack differs")
        if secondary.end != items[suppress + 1].offset:
            raise ValueError("Context cleanup protection end differs")
        if [(i.opname, i.arg) for i in items[cleanup : cleanup + 3]] != [
            ("COPY", 3),
            ("POP_EXCEPT", None),
            ("RERAISE", 1),
        ]:
            raise ValueError("Context unwind trailer differs")
        tail = [
            item
            for item in items[suppress + len(expected) : cleanup]
            if item.opname not in padding
        ]
        normal_cursor = outside
        while normal_cursor < handler and items[normal_cursor].opname in padding:
            normal_cursor += 1
        fallback = None
        shared_fallback = False
        if iterator_return is not None:
            jumps = [item for item in tail if item.opname not in padding]
            heads = [
                item
                for item in items[:outside]
                if item.opname == "FOR_ITER"
                and item.offset < items[outside].offset < item.jump_target
            ]
            if (
                len(jumps) != 1
                or jumps[0].opname not in JUMPS
                or not heads
                or jumps[0].jump_target != heads[-1].offset
            ):
                raise ValueError("Suppressed iterator return has another owner")
        elif parent_return:
            jumps = [item for item in tail if item.opname not in padding]
            if len(jumps) != 1 or jumps[0].opname not in JUMPS:
                raise ValueError("Suppressed parent return has no proven continuation")
            cursor = offsets[jumps[0].jump_target]
            if cursor < cleanup + 3:
                raise ValueError("Suppressed parent return enters its own cleanup")
            while items[cursor].opname in padding:
                cursor += 1
            normal_exit_end(items, cursor, depth)
            from pydecall.backends.context_loop_exits import parent_loop_exit_ranges

            heads = [
                i
                for i in items[:outside]
                if i.opname == "FOR_ITER"
                and i.offset < items[outside].offset < i.jump_target
            ]
            clone = find_exit_clone(
                items,
                offsets,
                parent_terminal + 1,
                handler,
                depth,
                asynchronous,
                cursor,
            )
            prefix_end = clone[0] if clone else handler
            if not heads and any(
                i.opname not in padding for i in items[parent_terminal + 1 : prefix_end]
            ):
                raise ValueError("Parent held return has an unexplained continuation")
            loop_clones = parent_loop_exit_ranges(
                items,
                offsets,
                cursor,
                depth,
                base // depth,
                heads[-1].offset if heads else None,
            )
        elif returning:
            significant = [i for i in tail if i.opname not in padding]
            if len(significant) == 1 and significant[0].opname in JUMPS:
                target = offsets[significant[0].jump_target]
                if target < cleanup + 3 or any(
                    i.opname not in padding for i in items[cleanup + 3 : target]
                ):
                    raise ValueError("Shared suppressed return enters another region")
                shared_fallback = True
            else:
                if (
                    not tail
                    or tail[-1].opname not in {"RETURN_CONST", "RETURN_VALUE"}
                    or any(i.jump_target is not None for i in tail)
                ):
                    raise ValueError(
                        "Suppressed held return has unmodeled continuation"
                    )
                fallback = tuple(render(items, suppress + len(expected), cleanup))
            copied_tail = (
                [i for i in items[clone[1] : handler] if i.opname not in padding]
                if clone
                else []
            )
            same_jump = (
                len(copied_tail) == len(significant) == 1
                and copied_tail[0].opname in JUMPS
                and significant[0].opname in JUMPS
                and copied_tail[0].jump_target == significant[0].jump_target
            )
            if clone is not None and (
                not same_jump
                and [signature(i) for i in copied_tail]
                != [signature(i) for i in significant]
            ):
                raise ValueError(
                    "Parent fallthrough exit clone has another continuation"
                )
        elif len(tail) == 1 and tail[0].opname in JUMPS:
            target = offsets[tail[0].jump_target]
            if target != outside and not (
                items[normal_cursor].opname in JUMPS
                and items[normal_cursor].jump_target == tail[0].jump_target
                and items[normal_cursor].stack_fallthrough
                == tail[0].stack_fallthrough
                == 0
            ):
                dropped = (
                    project_none_return_exit(
                        view, offsets, body, stop, outside, target, depth
                    )
                    if not asynchronous and outside < target < handler
                    else None
                )
                if dropped is None:
                    raise ValueError("Suppressed exit has another continuation")
                view, outside = dropped, target
        else:
            keys = [signature(i) for i in tail if i.opname not in padding]
            normal_positions = [
                index
                for index in range(outside, handler)
                if items[index].opname not in padding
            ]
            matches_end = (
                keys
                and [signature(items[i]) for i in normal_positions[-len(keys) :]]
                == keys
            )
            matches_terminal = (
                project
                and tail
                and tail[-1].opname in {"RETURN_CONST", "RETURN_VALUE"}
                and all(i.jump_target is None for i in tail)
                and [signature(items[i]) for i in normal_positions[: len(keys)]] == keys
            )
            if not (matches_end or matches_terminal):
                raise ValueError("Suppressed continuation differs")
        source = (
            tuple(render(view, body, stop, tail_return=True))
            if returning
            else tuple(render(view, body, stop))
        )
        projected = list(items)
        for i in range(anchor, outside):
            projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        projected[anchor] = replace(
            projected[anchor],
            opname="SOURCE_ASYNC_WITH" if asynchronous else "SOURCE_WITH",
            argval=(alias, source),
        )
        if returning and not parent_return and iterator_return is None:
            projected[outside] = replace(
                projected[outside],
                opname="NOP" if shared_fallback else "SOURCE_BLOCK",
                argval=fallback,
            )
        if clone is not None:
            for i in range(clone[0], handler):
                projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        if iterator_return is not None:
            for i in range(outside, iterator_return + 1):
                projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        for begin, finish in loop_clones:
            for i in range(begin, finish):
                projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        for i in range(handler, cleanup + 3):
            projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        return (
            tuple(projected) if project else render(tuple(projected), 0, len(projected))
        )
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(f"With region not implemented: {exc}") from exc
