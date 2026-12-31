"""Project an independently owned linear finalizer before composing other graphs."""

from dataclasses import replace

from pydecall.backends.exception_common import block
from pydecall.backends.finally_regions import _normal_boundary, _parts
from pydecall.core.errors import DecompilationError


def project_disjoint_finalizer(items, entries, render):
    if len(entries) <= 2:
        return None
    offsets = {item.offset: index for index, item in enumerate(items)}
    for primary in entries:
        if primary.lasti or primary.depth != 0:
            continue
        secondary = [e for e in entries if e.lasti and e.start == primary.target]
        if len(secondary) != 1 or secondary[0].depth != 1:
            continue
        edge = secondary[0]
        try:
            start, stop, handler, cleanup = (
                offsets[v]
                for v in (primary.start, primary.end, primary.target, edge.target)
            )
            if not start < stop < handler < cleanup or edge.end != edge.target:
                continue
            if items[handler].opname != "PUSH_EXC_INFO" or [
                (i.opname, i.arg) for i in items[cleanup - 1 : cleanup + 3]
            ] != [("RERAISE", 0), ("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]:
                continue
            finalizer = items[handler + 1 : cleanup - 1]
            if not finalizer or any(i.jump_target is not None for i in finalizer):
                continue
            expected = [part for item in finalizer for part in _parts(item)]
            if not expected:
                continue
            boundary, view = _normal_boundary(items, stop, handler, expected)
            spans = [
                (primary.start, items[boundary].offset),
                (primary.target, items[cleanup + 2].offset + items[cleanup + 2].size),
            ]
            remaining = [e for e in entries if e not in (primary, edge)]
            if any(
                e.start < right and left < e.end or left <= e.target < right
                for e in remaining
                for left, right in spans
            ):
                continue
            erased = set(range(start, boundary)) | set(range(handler, cleanup + 3))
            if any(
                index not in erased
                and offsets.get(item.jump_target) in erased
                and item.jump_target != primary.start
                for index, item in enumerate(items)
            ):
                continue
            source = [
                "try:\n" + block(render(items, start, stop)),
                "finally:\n" + block(render(items, handler + 1, cleanup - 1)),
            ]
            projected = list(view)
            for index in erased:
                projected[index] = replace(
                    projected[index],
                    opname="NOP",
                    arg=None,
                    argval=None,
                    jump_target=None,
                )
            projected[start] = replace(
                projected[start], opname="SOURCE_BLOCK", argval=tuple(source)
            )
            return tuple(projected), tuple(remaining)
        except (IndexError, KeyError, ValueError, DecompilationError):
            continue
    return None
