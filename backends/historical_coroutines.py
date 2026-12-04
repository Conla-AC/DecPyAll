"""Validate pre-3.12 await protocols without inventing later wrapper tables."""

import sys
from dataclasses import replace

from pydecall.core.errors import DecompilationError


def prepare_historical_frame(items, entries, frame_kind):
    version = sys.version_info[:2]
    offsets = {item.offset: index for index, item in enumerate(items)}
    projected = list(items)
    erased = set()
    try:
        if version == (3, 11):
            prefix = 0
            while items[prefix].opname in {"COPY_FREE_VARS", "MAKE_CELL"}:
                prefix += 1
            if [(i.opname, i.arg) for i in items[prefix : prefix + 3]] != [
                ("RETURN_GENERATOR", None),
                ("POP_TOP", None),
                ("RESUME", 0),
            ]:
                raise ValueError("Historical suspension entry differs")
            from pydecall.backends.coroutine_regions import _normal_heights

            _normal_heights(items, offsets, prefix + 2, entries)
            erased.update({prefix, prefix + 1})
        elif entries:
            raise ValueError("Pre-table frame unexpectedly has exception entries")
        elif version == (3, 10):
            expected = {"coroutine": 1, "generator": 0, "async_generator": 2}[
                frame_kind
            ]
            if (items[0].opname, items[0].arg) != ("GEN_START", expected):
                raise ValueError("Historical frame kind differs")
            erased.add(0)
        for index, item in enumerate(items):
            if item.opname != "GET_AWAITABLE":
                continue
            if item.arg not in ({0, 1, 2} if version == (3, 11) else {None}):
                raise ValueError("Historical await conversion kind differs")
            if (
                items[index + 1].opname != "LOAD_CONST"
                or items[index + 1].argval is not None
            ):
                raise ValueError("Historical await initial send value differs")
            if version == (3, 11):
                send = index + 2
                if items[send].opname != "SEND":
                    raise ValueError("Historical await sender is missing")
                finish = offsets[items[send].jump_target]
                if (
                    finish != send + 4
                    or items[send + 1].opname != "YIELD_VALUE"
                    or (items[send + 2].opname, items[send + 2].arg) != ("RESUME", 3)
                    or items[send + 3].opname != "JUMP_BACKWARD_NO_INTERRUPT"
                    or items[send + 3].jump_target != items[send].offset
                ):
                    raise ValueError("Historical await resume/exit graph differs")
            else:
                if items[index + 2].opname != "YIELD_FROM":
                    raise ValueError("Historical await delegation differs")
                finish = index + 3
            interior = {item.offset for item in items[index + 1 : finish]}
            if any(
                other.jump_target in interior and not index < position < finish
                for position, other in enumerate(items)
            ) or any(edge.target in interior for edge in entries):
                raise ValueError("External edge enters an await protocol")
            projected[index] = replace(item, opname="SOURCE_AWAIT", arg=None)
            erased.update(range(index + 1, finish))
        for index in erased:
            projected[index] = replace(
                projected[index], opname="NOP", arg=None, argval=None, jump_target=None
            )
        padding = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        groups = {}
        for edge in entries:
            if any(
                item.opname not in padding
                for item in projected
                if edge.start <= item.offset < edge.end
            ):
                groups.setdefault((edge.target, edge.depth, edge.lasti), []).append(
                    edge
                )
        remaining = []
        for group in groups.values():
            merged = []
            for edge in sorted(group, key=lambda value: value.start):
                if merged:
                    previous = merged[-1]
                    if previous.end > edge.start:
                        raise ValueError("Historical protection intervals overlap")
                    if all(
                        item.opname in padding
                        for item in projected
                        if previous.end <= item.offset < edge.start
                    ):
                        merged[-1] = previous._replace(end=edge.end)
                        continue
                merged.append(edge)
            remaining.extend(merged)
        return tuple(projected), tuple(sorted(remaining, key=lambda edge: edge.start))
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Historical await frame not implemented: {exc}"
        ) from exc
