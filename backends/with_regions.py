"""Recover one context-manager region with exact synchronous or await cleanup."""

import sys
from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, signature
from pydecall.backends.loop_bindings import loop_binding
from pydecall.core.compat import zip
from pydecall.core.errors import DecompilationError


def render_with_region(items, entries, render):
    if sys.version_info[:2] == (3, 11):
        from pydecall.backends.historical_with import render_historical_with

        return render_historical_with(items, entries, render)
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
            for left, right in zip(ordered, ordered[1:], strict=False):
                if left.end > right.start or any(
                    item.opname != "NOT_TAKEN"
                    and not (
                        item.opname == "JUMP_BACKWARD"
                        and ordered[0].start <= item.jump_target < ordered[-1].end
                        and item.stack_fallthrough == item.stack_taken == 0
                    )
                    for item in items
                    if left.end <= item.offset < right.start
                ):
                    raise ValueError("Context protection has executable gap")
            merged = ordered[0]._replace(end=ordered[-1].end)
            entries = tuple([merged] + [e for e in entries if e not in frames])
        if len(entries) != 2 or not all(e.lasti for e in entries):
            raise ValueError("Requires one context region and unwind cleanup")
        primary, secondary = sorted(entries, key=lambda e: e.start)
        depth = 2 if sys.version_info[:2] >= (3, 14) else 1
        if primary.depth != depth or secondary.depth != depth + 2:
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
        if returning and (
            items[outside].opname != "RETURN_VALUE"
            or any(item.opname not in padding for item in items[outside + 1 : handler])
        ):
            raise ValueError("Held return has unmodeled normal continuation")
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
        tail = items[suppress + len(expected) : cleanup]
        fallback = None
        if returning:
            if (
                not tail
                or tail[-1].opname not in {"RETURN_CONST", "RETURN_VALUE"}
                or any(i.jump_target is not None for i in tail)
            ):
                raise ValueError("Suppressed held return has unmodeled continuation")
            fallback = tuple(render(items, suppress + len(expected), cleanup))
        elif len(tail) == 1 and tail[0].opname in JUMPS:
            if offsets[tail[0].jump_target] != outside:
                raise ValueError("Suppressed exit has another continuation")
        else:
            keys = [signature(i) for i in tail if i.opname not in padding]
            normal_positions = [
                index
                for index in range(outside, handler)
                if items[index].opname not in padding
            ]
            if (
                not keys
                or len(normal_positions) < len(keys)
                or [signature(items[i]) for i in normal_positions[-len(keys) :]] != keys
            ):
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
        if returning:
            projected[outside] = replace(
                projected[outside], opname="SOURCE_BLOCK", argval=fallback
            )
        for i in range(handler, cleanup + 3):
            projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        return render(tuple(projected), 0, len(projected))
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(f"With region not implemented: {exc}") from exc
