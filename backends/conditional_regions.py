"""Locate a shared normal continuation when another branch terminates."""


def mixed_branch_join(items, offsets, begin, otherwise, end, breaks):
    """Return one forward continuation beyond a terminal true-arm suffix."""
    if not begin < otherwise < end or items[otherwise - 1].opname not in {
        "RETURN_VALUE",
        "RETURN_CONST",
        "RAISE_VARARGS",
        "RERAISE",
        "REGION_EXIT",
        "JUMP_BACKWARD",
        "JUMP_BACKWARD_NO_INTERRUPT",
    }:
        return None
    candidates = {
        offsets[item.jump_target]
        for index, item in enumerate(items[begin:otherwise], begin)
        if (item.opname == "JUMP_FORWARD" or item.opname.startswith("POP_JUMP"))
        and (not breaks or index not in breaks)
        and item.jump_target in offsets
        and otherwise < offsets[item.jump_target] <= end
    }
    return next(iter(candidates)) if len(candidates) == 1 else None


def branch_falls_through(items, offsets, begin, end):
    """Follow normal edges to distinguish a terminal suffix from a terminal arm."""
    pending = [begin]
    visited = set()
    while pending:
        index = pending.pop()
        if index == end:
            return True
        if index in visited or not begin <= index < end:
            continue
        visited.add(index)
        item = items[index]
        if item.opname in {
            "RETURN_VALUE",
            "RETURN_CONST",
            "RAISE_VARARGS",
            "RERAISE",
            "REGION_EXIT",
        }:
            continue
        if item.jump_target is not None:
            destination = offsets.get(item.jump_target)
            if destination is not None:
                pending.append(destination)
            if item.opname in {
                "JUMP_FORWARD",
                "JUMP_BACKWARD",
                "JUMP_BACKWARD_NO_INTERRUPT",
            }:
                continue
        pending.append(index + 1)
    return False
