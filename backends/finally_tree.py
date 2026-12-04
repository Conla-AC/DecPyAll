"""Reduce verified finalizer leaves to statement and abrupt-exit source regions."""

from collections import defaultdict
from dataclasses import replace

from pydecall.backends.exception_common import block
from pydecall.core.compat import dataclass
from pydecall.core.errors import DecompilationError, UnbalancedStackError

_GAPS = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
_ABRUPT = {"RETURN_VALUE", "RETURN_CONST", "RAISE_VARARGS"}


@dataclass(frozen=True, slots=True)
class Leaf:
    primary: object
    secondary: object
    start: int
    continuation: int
    handler: int
    unwind_end: int
    source: tuple[str, ...]
    continuation_view: tuple
    returning: bool = False
    raising: bool = False


def _offsets(instructions):
    result = {item.offset: index for index, item in enumerate(instructions)}
    result[instructions[-1].offset + instructions[-1].size] = len(instructions)
    return result


def _coalesce_primary(entries, instructions):
    offsets = _offsets(instructions)
    groups, secondary = defaultdict(list), []
    for entry in entries:
        if entry.depth == 0 and not entry.lasti:
            groups[entry.target].append(entry)
        elif entry.depth == 1 and entry.lasti:
            secondary.append(entry)
        else:
            raise ValueError("Nested region requires an unmodeled unwind depth")
    result = []
    for group in groups.values():
        merged = []
        for entry in sorted(group, key=lambda value: (value.start, value.end)):
            if merged:
                previous = merged[-1]
                gap = instructions[offsets[previous.end] : offsets[entry.start]]
                if entry.start <= previous.end or all(
                    item.opname in _GAPS for item in gap
                ):
                    merged[-1] = previous._replace(end=max(previous.end, entry.end))
                    continue
            merged.append(entry)
        result.extend(merged)
    return tuple(sorted(result + secondary, key=lambda value: (value.start, value.end)))


def _leaf(instructions, primary, entries, render):
    from pydecall.backends.finally_regions import _normal_boundary, _parts

    offsets = _offsets(instructions)
    start, stop, handler = (
        offsets[value] for value in (primary.start, primary.end, primary.target)
    )
    candidates = [
        entry
        for entry in entries
        if entry.depth == 1 and entry.lasti and entry.start == primary.target
    ]
    if len(candidates) != 1:
        raise ValueError("Leaf has no unique cleanup edge")
    secondary = candidates[0]
    cleanup = offsets[secondary.target]
    raising = stop == handler
    if (
        not start < stop <= handler < cleanup
        or secondary.end != secondary.target
        or instructions[handler].opname != "PUSH_EXC_INFO"
        or [(item.opname, item.arg) for item in instructions[cleanup - 1 : cleanup + 3]]
        != [("RERAISE", 0), ("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]
        or any(
            item.opname == "CHECK_EXC_MATCH"
            for item in instructions[handler + 1 : cleanup - 1]
        )
        or any(
            item.opname in _ABRUPT and not (raising and item.opname == "RAISE_VARARGS")
            for item in instructions[start:stop]
        )
    ):
        raise ValueError("Leaf does not match a verified straight finalizer")
    branched = any(
        item.jump_target is not None or (item.opname, item.arg) == ("RERAISE", 0)
        for item in instructions[handler + 1 : cleanup - 1]
    )
    if raising:
        active = [item for item in instructions[start:stop] if item.opname not in _GAPS]
        if not active or active[-1].opname not in {"RAISE_VARARGS", "RAISE_BLOCK"}:
            raise ValueError("Nested raising leaf has no proven raising exit")
        continuation, view = stop, instructions
    elif branched:
        from pydecall.backends.finally_branches import _Graph

        graph = _Graph(instructions, _parts)
        limits = graph.starts[stop], graph.starts[handler]
        exits = graph.corresponding_exits(
            graph.starts[stop],
            graph.starts[handler + 1],
            limits,
            (graph.starts[handler + 1], graph.starts[cleanup]),
        )
        for cursor in exits[1:]:
            graph.equivalent_continuations(exits[0], cursor, limits)
        view, continuation, _ = graph.continuation_view(
            exits[0], limits, whole_region=True
        )
    else:
        expected = [
            key
            for item in instructions[handler + 1 : cleanup - 1]
            for key in _parts(item)
        ]
        continuation, view = _normal_boundary(instructions, stop, handler, expected)
    try:
        tried = render(instructions, start, stop)
        returning = False
    except UnbalancedStackError:
        tried = render(instructions, start, stop, tail_return=True)
        returning = True
    if branched:
        from pydecall.backends.finally_branches import finalizer_source

        finalizer = finalizer_source(instructions, handler, cleanup, render)
    else:
        finalizer = render(instructions, handler + 1, cleanup - 1)
    source = ("try:\n" + block(tried), "finally:\n" + block(finalizer))
    return Leaf(
        primary,
        secondary,
        start,
        continuation,
        handler,
        cleanup + 3,
        source,
        view,
        returning,
        raising,
    )


def _collapse(instructions, entries, leaf):
    offsets = _offsets(instructions)
    start = instructions[leaf.start].offset
    normal_end = instructions[leaf.continuation].offset
    unwind_start = instructions[leaf.handler].offset
    unwind_end = (
        instructions[leaf.unwind_end].offset
        if leaf.unwind_end < len(instructions)
        else instructions[-1].offset + instructions[-1].size
    )
    masked = list(leaf.continuation_view)
    for index in range(leaf.start, leaf.continuation):
        masked[index] = replace(masked[index], opname="NOP")
    masked[leaf.start] = replace(
        masked[leaf.start],
        opname="RAISE_BLOCK"
        if leaf.raising
        else "RETURN_BLOCK"
        if leaf.returning
        else "SOURCE_BLOCK",
        arg=None,
        argval=leaf.source,
        jump_target=None,
    )
    for index in range(leaf.handler, leaf.unwind_end):
        masked[index] = replace(masked[index], opname="NOP")
    projected = []
    for entry in entries:
        if entry is leaf.primary or entry is leaf.secondary:
            continue
        begin, end = entry.start, entry.end
        if entry.depth == 0 and not entry.lasti:
            if begin < unwind_end and end > unwind_start:
                if not unwind_start <= begin < end <= unwind_end:
                    raise ValueError(
                        "Parent interval crosses an unsupported unwind boundary"
                    )
                begin, end = start, normal_end
            elif begin < unwind_start and end > start:
                indices = range(offsets[begin], offsets[end])
                removed = any(
                    leaf.start <= index < leaf.handler
                    and instructions[index].opname not in _GAPS
                    and masked[index].opname in _GAPS
                    for index in indices
                )
                if removed or begin < normal_end and end > start:
                    active = [
                        index for index in indices if masked[index].opname not in _GAPS
                    ]
                    begin = min(start, masked[active[0]].offset) if active else start
                    active_end = (
                        masked[active[-1]].offset + masked[active[-1]].size
                        if active
                        else normal_end
                    )
                    end = max(normal_end, active_end)
            # Compiler-only NOP gaps must not become a separate lexical region.
            index = offsets[end]
            while index < len(masked) and masked[index].opname in _GAPS:
                index += 1
            if index < len(masked):
                end = masked[index].offset
            entry = entry._replace(start=begin, end=end)
        projected.append(entry)
    return tuple(masked), _coalesce_primary(projected, tuple(masked))


def render_finally_tree(instructions, entries, render):
    """Recover reducible nested/adjacent regions; never alter the raw input proof."""
    from pydecall.backends.finally_regions import render_finally_region

    try:
        current, working = instructions, _coalesce_primary(entries, instructions)
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Exception tree layout not implemented: {exc}"
        ) from exc
    # Each successful collapse removes a handler target. Bound work by the input
    # graph, not an arbitrary fixed number of valid sequential regions.
    limit = (
        len({entry.target for entry in working if entry.depth == 0 and not entry.lasti})
        + 1
    )
    for _ in range(limit):
        if len(working) == 2:
            return render_finally_region(current, working, render)
        groups = defaultdict(list)
        for entry in working:
            if entry.depth == 0 and not entry.lasti:
                groups[entry.target].append(entry)
        reduced = False
        for target in sorted(groups):
            if len(groups[target]) != 1:
                continue
            try:
                child = _leaf(current, groups[target][0], working, render)
                if child.unwind_end >= len(current):
                    continue  # Preserve the root cleanup trailer for final rendering.
                current, working = _collapse(current, working, child)
            except (ValueError, KeyError, IndexError, UnbalancedStackError):
                continue
            reduced = True
            break
        if not reduced:
            raise DecompilationError(
                "Exception tree has no verified reducible finally leaf"
            )
    raise DecompilationError("Exception finally-tree reduction budget exceeded")
