"""Project a proven context leaf while preserving the owners of other regions."""

import sys
from bisect import bisect_left

from pydecall.core.errors import DecompilationError

PADDING = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}


def project_context_leaf(items, entries, render):
    offsets = {item.offset: index for index, item in enumerate(items)}
    positions = tuple(offsets)
    owners = {}
    for edge in entries:
        index = offsets[edge.target]
        if (
            items[index].opname == "PUSH_EXC_INFO"
            and index + 1 < len(items)
            and items[index + 1].opname == "WITH_EXCEPT_START"
        ):
            owners.setdefault(edge.target, []).append(edge)
    intrinsic = 2 if sys.version_info[:2] >= (3, 14) else 1
    if (
        len(owners) < 2
        and len(entries) <= (4 if sys.version_info[:2] == (3, 11) else 2)
        and all(group[0].depth == intrinsic for group in owners.values())
    ):
        return None
    candidates = sorted(
        owners.values(), key=lambda group: (-group[0].depth, group[0].start)
    )
    for primary in candidates:
        handler = primary[0].target
        secondary = [edge for edge in entries if edge.start == handler and edge.lasti]
        if len(secondary) != 1:
            continue
        unwind = secondary[0].target
        cleanup = [edge for edge in entries if edge.target == unwind]
        selected = primary + cleanup
        if any(
            edge.depth != primary[0].depth + 2 or not edge.lasti for edge in cleanup
        ):
            continue
        local = tuple(selected)
        from pydecall.backends.with_regions import render_with_region

        try:
            projected = render_with_region(
                items,
                local,
                render,
                project=True,
                preceding_handlers=tuple(
                    edge
                    for edge in entries
                    if edge not in selected and not edge.lasti and edge.depth == 0
                ),
            )
        except DecompilationError:
            continue
        remaining = []
        for edge in entries:
            if edge in selected:
                continue
            if projected[offsets[edge.target]].opname in PADDING:
                break
            start = bisect_left(positions, edge.start)
            end = bisect_left(positions, edge.end)
            current = projected[start:end]
            if (
                any(item.opname not in PADDING for item in current)
                or current == items[start:end]
            ):
                remaining.append(edge)
        else:
            if len(remaining) >= len(entries):
                continue
            groups = {}
            for edge in remaining:
                groups.setdefault((edge.target, edge.depth, edge.lasti), []).append(
                    edge
                )
            merged = []
            for group in groups.values():
                combined = []
                for edge in sorted(group, key=lambda value: value.start):
                    if (
                        combined
                        and combined[-1].end <= edge.start
                        and all(
                            item.opname in PADDING
                            for item in projected[
                                bisect_left(positions, combined[-1].end) : bisect_left(
                                    positions, edge.start
                                )
                            ]
                        )
                    ):
                        combined[-1] = combined[-1]._replace(end=edge.end)
                    else:
                        combined.append(edge)
                merged.extend(combined)
            return projected, tuple(sorted(merged, key=lambda edge: edge.start))
    return None
