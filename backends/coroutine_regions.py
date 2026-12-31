"""Validate coroutine framing and await SEND/yield/throw continuations."""

import sys
from dataclasses import replace

from pydecall.core.errors import DecompilationError


def _normal_heights(items, offsets, begin, entries=(), implicit_handler=None):
    heights = {begin: 0}
    work = [begin]
    for edge in entries:
        target = offsets[edge.target]
        if target == implicit_handler:
            continue
        depth = edge.depth + 1 + int(edge.lasti)
        if target in heights and heights[target] != depth:
            raise ValueError("Coroutine exceptional entry stack differs")
        if target not in heights:
            heights[target] = depth
            work.append(target)
    terminal = {
        "RETURN_VALUE",
        "RETURN_CONST",
        "RAISE_VARARGS",
        "RERAISE",
        "RETURN_GENERATOR",
    }
    unconditional = {"JUMP_FORWARD", "JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
    while work:
        index = work.pop()
        item = items[index]
        if item.opname in terminal:
            continue
        successors = []
        if item.jump_target is not None:
            successors.append((offsets[item.jump_target], item.stack_taken))
        if item.opname not in unconditional and index + 1 < len(items):
            successors.append((index + 1, item.stack_fallthrough))
        for following, effect in successors:
            depth = heights[index] + effect
            if following < begin or depth < 0:
                raise ValueError(
                    "Coroutine normal stack path underflows or escapes frame"
                )
            if following in heights:
                if heights[following] != depth:
                    raise ValueError("Coroutine normal stack merge differs")
            else:
                heights[following] = depth
                work.append(following)
    return heights


def prepare_coroutine(items, entries, *, frame_kind="coroutine"):
    if sys.version_info[:2] < (3, 12):
        from pydecall.backends.historical_coroutines import prepare_historical_frame

        return prepare_historical_frame(items, entries, frame_kind)
    offsets = {item.offset: i for i, item in enumerate(items)}
    try:
        prefix = 0
        while items[prefix].opname in {"COPY_FREE_VARS", "MAKE_CELL"}:
            prefix += 1
        if [(i.opname, i.arg) for i in items[prefix : prefix + 3]] != [
            ("RETURN_GENERATOR", None),
            ("POP_TOP", None),
            ("RESUME", 0),
        ]:
            raise ValueError("Coroutine entry shape differs")
        handler = len(items) - 2
        if [(i.opname, i.arg) for i in items[handler:]] != [
            ("CALL_INTRINSIC_1", 3),
            ("RERAISE", 1),
        ]:
            raise ValueError("Coroutine implicit exception trailer differs")
        wrapper = [
            e
            for e in entries
            if e.depth == 0 and e.lasti and e.target == items[handler].offset
        ]
        throwing = [e for e in entries if e not in wrapper]
        if not wrapper or min(e.start for e in wrapper) != items[prefix + 2].offset:
            raise ValueError("Coroutine implicit protection starts elsewhere")
        heights = _normal_heights(items, offsets, prefix + 2, entries, handler)
        covered = set()
        for edge in wrapper:
            if edge.end > items[handler].offset:
                raise ValueError("Wrapper covers its own handler")
            covered.update(
                i
                for i, item in enumerate(items)
                if edge.start <= item.offset < edge.end
            )
        projected = list(items)
        erased = {prefix, prefix + 1, handler, handler + 1}
        gap_allowed = set()
        consumed = []
        for index, item in enumerate(items):
            delegated = frame_kind == "generator" and (
                item.opname == "GET_YIELD_FROM_ITER"
                or sys.version_info[:2] >= (3, 15)
                and item.opname == "GET_ITER"
                and item.arg == 3
            )
            if item.opname != "GET_AWAITABLE" and not delegated:
                continue
            if not delegated and item.arg not in {0, 1, 2}:
                raise ValueError("Await conversion kind differs")
            cursor = index + 1
            if sys.version_info[:2] >= (3, 15) and not delegated:
                if items[cursor].opname != "PUSH_NULL":
                    raise ValueError("Await sender slot missing")
                cursor += 1
            if (
                items[cursor].opname not in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
                or items[cursor].argval is not None
            ):
                raise ValueError("Await initial send value is not None")
            send = cursor + 1
            if items[send].opname != "SEND":
                raise ValueError("Await send instruction missing")
            finish = offsets[items[send].jump_target]
            inline_throw = (
                finish == send + 5 and items[send + 4].opname == "CLEANUP_THROW"
            )
            if (finish != send + 4 and not inline_throw) or items[
                finish
            ].opname != "END_SEND":
                raise ValueError("Await send exit differs")
            if (
                items[send + 1].opname != "YIELD_VALUE"
                or items[send + 2].opname != "RESUME"
                or items[send + 2].arg != (2 if delegated else 3)
                or items[send + 3].opname != "JUMP_BACKWARD_NO_INTERRUPT"
                or items[send + 3].jump_target != items[send].offset
            ):
                raise ValueError("Await suspension continuation differs")
            edges = [
                e
                for e in throwing
                if e.start == items[send + 1].offset
                and e.end == items[send + 2].offset
                and not e.lasti
                and e.depth == heights.get(send + 1)
            ]
            if len(edges) != 1:
                raise ValueError("Await throw edge is not unique")
            cleanup = offsets[edges[0].target]
            continuation = cleanup + 1
            if not inline_throw:
                while (
                    continuation < min(len(items), cleanup + 4)
                    and items[continuation].opname == "EXTENDED_ARG"
                ):
                    continuation += 1
            if inline_throw:
                if cleanup != send + 4:
                    raise ValueError("Inline await throw target differs")
            elif (
                items[cleanup].opname != "CLEANUP_THROW"
                or continuation >= len(items)
                or items[continuation].opname
                not in {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
                or items[continuation].jump_target != items[finish].offset
            ):
                raise ValueError("Await thrown exception continuation differs")
            consumed += edges
            erased.update(range(index + 1, finish + 1))
            erased.add(cleanup)
            gap_allowed.add(send + 1)
            if not inline_throw:
                erased.update(range(cleanup + 1, continuation + 1))
                gap_allowed.update(range(cleanup + 1, continuation + 1))
            projected[index] = replace(
                item,
                opname="SOURCE_YIELD_FROM" if delegated else "SOURCE_AWAIT",
                arg=None,
            )
        user = [edge for edge in throwing if edge not in consumed]
        if any(
            edge.target >= items[handler].offset
            or items[offsets[edge.target]].opname == "CLEANUP_THROW"
            for edge in user
        ):
            raise ValueError("Unmodeled await cleanup edge")
        for edge in user:
            covered.update(
                i
                for i, item in enumerate(items)
                if edge.start <= item.offset < edge.end
            )
        for index in range(prefix + 2, handler):
            item = items[index]
            if item.opname in {
                "JUMP_FORWARD",
                "JUMP_BACKWARD",
                "JUMP_BACKWARD_NO_INTERRUPT",
            }:
                target = offsets.get(item.jump_target)
                if (
                    target is not None
                    and prefix + 2 <= target < handler
                    and index in heights
                    and target in heights
                    and item.stack_fallthrough == item.stack_taken == 0
                    and heights[index] == heights[target]
                ):
                    gap_allowed.add(index)
            if item.opname in {"POP_JUMP_IF_NONE", "POP_JUMP_IF_NOT_NONE"}:
                target = offsets.get(item.jump_target)
                if (
                    target is not None
                    and prefix + 2 <= target < handler
                    and index in heights
                    and heights[index] >= 1
                    and item.stack_fallthrough == item.stack_taken == -1
                    and heights.get(target) == heights[index] - 1
                    and heights.get(index + 1) == heights[index] - 1
                ):
                    # Identity-to-None branches cannot raise. The compiler may
                    # omit their protection without opening a throwing path;
                    # prove both successors instead of ignoring arbitrary gaps.
                    gap_allowed.add(index)
            if (
                index not in covered
                and index not in gap_allowed
                and items[index].opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
            ):
                raise ValueError("Coroutine wrapper has unexplained coverage gap")
        for index in erased:
            projected[index] = replace(
                projected[index], opname="NOP", arg=None, argval=None, jump_target=None
            )
        gaps = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        groups = {}
        for edge in user:
            if not any(
                item.opname not in gaps
                for item in projected
                if edge.start <= item.offset < edge.end
            ):
                continue
            groups.setdefault((edge.target, edge.depth, edge.lasti), []).append(edge)
        remaining = []
        for group in groups.values():
            merged = []
            for edge in sorted(group, key=lambda e: e.start):
                if merged:
                    previous = merged[-1]
                    if previous.end > edge.start:
                        raise ValueError("Coroutine user intervals overlap")
                    between = [
                        item
                        for item in projected
                        if previous.end <= item.offset < edge.start
                    ]
                    if all(item.opname in gaps for item in between):
                        merged[-1] = previous._replace(end=edge.end)
                        continue
                merged.append(edge)
            remaining.extend(merged)
        return tuple(projected[:handler]), tuple(
            sorted(remaining, key=lambda e: (e.start, e.end))
        )
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Coroutine await region not implemented: {exc}"
        ) from exc
