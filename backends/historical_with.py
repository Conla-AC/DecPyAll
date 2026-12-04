"""Recover the 3.11 context layout with unwind cleanup before suppression."""

from dataclasses import replace

from pydecall.backends.context_exits import (
    find_exit_clone,
    held_parent_exits,
    normal_exit_end,
)
from pydecall.backends.exception_common import JUMPS, signature
from pydecall.backends.loop_bindings import loop_binding
from pydecall.backends.loop_regions import iterator_return_cleanup
from pydecall.core.compat import zip
from pydecall.core.errors import DecompilationError


def render_historical_with(items, entries, render, *, project=False):
    offsets = {item.offset: index for index, item in enumerate(items)}
    padding = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
    try:
        if not entries or not all(edge.lasti for edge in entries):
            raise ValueError("Nested user context handlers are not modeled")
        level = min(edge.depth for edge in entries)
        if level < 1 or not project and level != 1:
            raise ValueError("Historical context stack owner differs")
        primary = sorted(
            (edge for edge in entries if edge.depth == level), key=lambda e: e.start
        )
        secondary = [edge for edge in entries if edge.depth == level + 2]
        if not primary or len(secondary) != 2 or len(primary) + 2 != len(entries):
            raise ValueError("Historical context protection depths differ")
        if len({edge.target for edge in primary}) != 1:
            raise ValueError("Historical context cleanup owners differ")
        for left, right in zip(primary, primary[1:], strict=False):
            if left.end > right.start or any(
                item.opname not in padding
                and not (
                    item.opname == "JUMP_BACKWARD"
                    and primary[0].start <= item.jump_target < primary[-1].end
                    and item.stack_fallthrough == item.stack_taken == 0
                )
                for item in items
                if left.end <= item.offset < right.start
            ):
                raise ValueError("Historical context has an unmodeled protection gap")
        start, stop, handler = (
            offsets[value]
            for value in (primary[0].start, primary[-1].end, primary[0].target)
        )
        cursor = start - 1
        while cursor >= 0 and items[cursor].opname in padding:
            cursor -= 1
        asynchronous = items[cursor].opname == "SOURCE_AWAIT"
        if asynchronous and items[cursor].argval != 1:
            raise ValueError("Historical context entry await kind differs")
        anchor = (cursor if asynchronous else start) - 1
        if items[anchor].opname != (
            "BEFORE_ASYNC_WITH" if asynchronous else "BEFORE_WITH"
        ):
            raise ValueError("Historical context entry differs")
        if items[start].opname == "POP_TOP":
            view, body, alias = items, start + 1, ""
        else:
            view, body, alias = loop_binding(items, start, stop)
        cursor = stop
        while cursor < handler and items[cursor].opname in padding:
            cursor += 1
        returning = items[cursor].opname == "SWAP"
        if returning:
            if items[cursor].arg != 2:
                raise ValueError("Historical held-return permutation differs")
            cursor += 1
        normal = items[cursor : cursor + 5]
        if (
            len(normal) != 5
            or any(i.opname != "LOAD_CONST" or i.argval is not None for i in normal[:3])
            or [(i.opname, i.arg) for i in normal[3:]] != [("PRECALL", 2), ("CALL", 2)]
        ):
            raise ValueError("Historical context normal exit differs")
        outside = cursor + 5
        if asynchronous:
            if items[outside].opname != "SOURCE_AWAIT" or items[outside].argval != 2:
                raise ValueError("Historical normal exit await differs")
            outside += 1
            while items[outside].opname in padding:
                outside += 1
        if items[outside].opname != "POP_TOP":
            raise ValueError("Historical exit result is not discarded")
        outside += 1
        parent_return = False
        parent_terminal = None
        iterator_return = None
        loop_clones = ()
        clone = None
        if returning:
            parent_levels = (
                level
                - 1
                - sum(
                    item.opname == "FOR_ITER"
                    and item.offset < items[outside].offset < item.jump_target
                    for item in items[:outside]
                )
            )
            if project:
                iterator_return = iterator_return_cleanup(items, outside, handler)
            if iterator_return is not None:
                pass
            elif (
                project
                and parent_levels > 0
                and items[outside].opname != "RETURN_VALUE"
            ):
                parent_terminal = held_parent_exits(
                    items, outside, handler, 1, parent_levels
                )
                parent_return = True
            else:
                if items[outside].opname != "RETURN_VALUE":
                    raise ValueError("Historical held-return continuation differs")
                cursor = outside + 1
                while cursor < handler and items[cursor].opname in padding:
                    cursor += 1
                if cursor < handler:
                    clone = (
                        cursor,
                        normal_exit_end(items, cursor, 1, asynchronous=asynchronous),
                    )
        if (
            items[handler].opname != "PUSH_EXC_INFO"
            or items[handler + 1].opname != "WITH_EXCEPT_START"
        ):
            raise ValueError("Historical context exception invocation differs")
        branch = handler + 2
        if asynchronous:
            if items[branch].opname != "SOURCE_AWAIT" or items[branch].argval != 2:
                raise ValueError("Historical exceptional exit await differs")
            branch += 1
            while items[branch].opname in padding:
                branch += 1
        if items[branch].opname != "POP_JUMP_IF_TRUE":
            raise ValueError("Historical suppression branch differs")
        suppress = offsets[items[branch].jump_target]
        cleanup_targets = {edge.target for edge in secondary}
        if len(cleanup_targets) != 1:
            raise ValueError("Historical unwind owners differ")
        cleanup = offsets[cleanup_targets.pop()]
        if (
            cleanup != branch + 2
            or items[branch + 1].opname != "RERAISE"
            or items[branch + 1].arg != 2
            or [(i.opname, i.arg) for i in items[cleanup : cleanup + 3]]
            != [("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]
            or cleanup + 3 != suppress
            or [i.opname for i in items[suppress : suppress + 4]]
            != ["POP_TOP", "POP_EXCEPT", "POP_TOP", "POP_TOP"]
        ):
            raise ValueError("Historical suppression/unwind permutation differs")
        expected = {
            (items[handler].offset, items[cleanup].offset, items[cleanup].offset),
            (items[suppress].offset, items[suppress + 1].offset, items[cleanup].offset),
        }
        if {(edge.start, edge.end, edge.target) for edge in secondary} != expected:
            raise ValueError("Historical context unwind intervals differ")
        normal_tail = [i for i in items[outside:handler] if i.opname not in padding]
        fallback_source = None
        if iterator_return is not None:
            target = suppress + 4
            while items[target].opname in padding:
                target += 1
            heads = [
                item
                for item in items[:outside]
                if item.opname == "FOR_ITER"
                and item.offset < items[outside].offset < item.jump_target
            ]
            if (
                not heads
                or items[target].opname not in JUMPS
                or items[target].jump_target != heads[-1].offset
            ):
                raise ValueError("Historical iterator suppression owner differs")
            erased = list(range(anchor + 1, iterator_return + 1)) + list(
                range(handler, suppress + 4)
            )
        elif parent_return:
            cursor = suppress + 4
            while items[cursor].opname in padding:
                cursor += 1
            normal_exit_end(items, cursor, 1)
            from pydecall.backends.context_loop_exits import parent_loop_exit_ranges

            heads = [
                i
                for i in items[:outside]
                if i.opname == "FOR_ITER"
                and i.offset < items[outside].offset < i.jump_target
            ]
            clone = find_exit_clone(
                items, offsets, parent_terminal + 1, handler, 1, asynchronous, cursor
            )
            prefix_end = clone[0] if clone else handler
            if not heads and any(
                i.opname not in padding for i in items[parent_terminal + 1 : prefix_end]
            ):
                raise ValueError(
                    "Historical parent return has an unexplained continuation"
                )
            loop_clones = parent_loop_exit_ranges(
                items,
                offsets,
                cursor,
                1,
                parent_levels,
                heads[-1].offset if heads else None,
            )
            erased = list(range(anchor + 1, outside)) + list(
                range(handler, suppress + 4)
            )
            if clone is not None:
                erased += list(range(clone[0], handler))
        elif returning:
            fallback = [i for i in items[suppress + 4 :] if i.opname not in padding]
            if (
                not fallback
                or fallback[-1].opname not in {"RETURN_CONST", "RETURN_VALUE"}
                or any(i.jump_target is not None for i in fallback)
            ):
                raise ValueError("Historical suppressed return tail differs")
            fallback_source = tuple(render(items, suppress + 4, len(items)))
            if clone is not None:
                tail = [i for i in items[clone[1] : handler] if i.opname not in padding]
                if not (
                    len(tail) == 1
                    and tail[0].opname in JUMPS
                    and offsets[tail[0].jump_target] == suppress + 4
                ) and [signature(i) for i in tail] != [signature(i) for i in fallback]:
                    raise ValueError("Historical parent exit clone differs")
            erased = list(range(anchor + 1, outside)) + list(range(handler, len(items)))
            if clone is not None:
                erased += list(range(clone[0], handler))
        elif len(normal_tail) == 1 and normal_tail[0].opname in JUMPS:
            join = offsets[normal_tail[0].jump_target]
            if join < suppress + 4 or any(
                i.opname not in padding for i in items[suppress + 4 : join]
            ):
                raise ValueError("Historical context continuation differs")
            erased = range(anchor + 1, join)
        else:
            fallback = [i for i in items[suppress + 4 :] if i.opname not in padding]
            if (
                not normal_tail
                or normal_tail[-1].opname not in {"RETURN_VALUE", "RETURN_CONST"}
                or any(i.jump_target is not None for i in normal_tail + fallback)
                or [signature(i) for i in normal_tail]
                != [signature(i) for i in fallback]
            ):
                raise ValueError("Historical suppressed continuation differs")
            erased = list(range(anchor + 1, outside)) + list(range(handler, len(items)))
        source = (
            tuple(render(view, body, stop, tail_return=True))
            if returning
            else tuple(render(view, body, stop))
        )
        projected = list(items)
        for index in erased:
            projected[index] = replace(
                projected[index], opname="NOP", arg=None, argval=None, jump_target=None
            )
        for begin, finish in loop_clones:
            for index in range(begin, finish):
                projected[index] = replace(
                    projected[index],
                    opname="NOP",
                    arg=None,
                    argval=None,
                    jump_target=None,
                )
        projected[anchor] = replace(
            projected[anchor],
            opname="SOURCE_ASYNC_WITH" if asynchronous else "SOURCE_WITH",
            arg=None,
            argval=(alias, source),
            jump_target=None,
        )
        if returning and not parent_return and iterator_return is None:
            projected[outside] = replace(
                projected[outside],
                opname="SOURCE_BLOCK",
                arg=None,
                argval=fallback_source,
                jump_target=None,
            )
        return (
            tuple(projected) if project else render(tuple(projected), 0, len(projected))
        )
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Historical context region not implemented: {exc}"
        ) from exc
