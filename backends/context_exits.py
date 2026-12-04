"""Validate ordinary and held-value parent exit invocation sequences."""

from pydecall.backends.loop_regions import iterator_return_cleanup

PADDING = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}


def normal_exit_end(items, begin, depth, *, asynchronous=None):
    normal = items[begin : begin + 3]
    if len(normal) != 3 or any(
        item.opname not in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
        or item.argval is not None
        for item in normal
    ):
        raise ValueError("Context exit invocation differs")
    cursor = begin + 3
    if items[cursor].opname == "PRECALL":
        if items[cursor].arg != depth + 1:
            raise ValueError("Context exit precall argument differs")
        cursor += 1
    if (items[cursor].opname, items[cursor].arg) != ("CALL", depth + 1):
        raise ValueError("Context exit call argument differs")
    cursor += 1
    awaiting = items[cursor].opname == "SOURCE_AWAIT"
    if asynchronous is not None and awaiting != asynchronous:
        raise ValueError("Context exit await kind differs")
    if awaiting:
        if items[cursor].argval != 2:
            raise ValueError("Parent exit await conversion differs")
        cursor += 1
        while items[cursor].opname in PADDING:
            cursor += 1
    if items[cursor].opname != "POP_TOP":
        raise ValueError("Parent exit result is not discarded")
    return cursor + 1


def held_parent_exits(items, cursor, handler, depth, levels):
    swaps = [("SWAP", 3), ("SWAP", 2)] if depth == 2 else [("SWAP", 2)]
    for _ in range(levels):
        if [
            (item.opname, item.arg) for item in items[cursor : cursor + len(swaps)]
        ] != swaps:
            raise ValueError("Parent held-return permutation differs")
        cursor = normal_exit_end(items, cursor + len(swaps), depth)
        while items[cursor].opname in PADDING:
            cursor += 1
    if items[cursor].opname != "RETURN_VALUE":
        returned = iterator_return_cleanup(items, cursor, handler)
        if returned is not None:
            return returned
        raise ValueError("Parent held return has no terminal return")
    return cursor


def _continuation(items, offsets, index):
    seen = set()
    while index not in seen:
        seen.add(index)
        if items[index].opname in PADDING:
            index += 1
        elif items[index].opname in {
            "JUMP_FORWARD",
            "JUMP_BACKWARD",
            "JUMP_BACKWARD_NO_INTERRUPT",
        }:
            index = offsets[items[index].jump_target]
        else:
            return index
    raise ValueError("Parent continuation has a nonproductive jump cycle")


def find_exit_clone(items, offsets, begin, handler, depth, asynchronous, continuation):
    last = handler - 1
    while last >= begin and items[last].opname in PADDING:
        last -= 1
    if (
        last < begin
        or items[last].jump_target is None
        or items[last].opname
        not in {"JUMP_FORWARD", "JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
    ):
        return None
    if _continuation(items, offsets, offsets[items[last].jump_target]) != _continuation(
        items, offsets, continuation
    ):
        return None
    matches = []
    for index in range(begin, last):
        if (
            items[index].opname not in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
            or items[index].argval is not None
        ):
            continue
        try:
            end = normal_exit_end(items, index, depth, asynchronous=asynchronous)
        except (ValueError, IndexError):
            continue
        if end <= last and all(i.opname in PADDING for i in items[end:last]):
            matches.append((index, end))
    if len(matches) > 1:
        raise ValueError("Parent exit clone is ambiguous")
    return matches[0] if matches else None
