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
