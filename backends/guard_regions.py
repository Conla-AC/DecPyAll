"""Recover a skip-condition plus None guard sharing explicit destinations."""

from pydecall.core.errors import DecompilationError


def length_guard(items, offsets, begin, test, failure, end, render):
    skip = offsets.get(items[test].jump_target)
    if skip is None or skip == failure or not test < skip <= end:
        return None
    terminal = min(skip, failure) - 1
    if items[terminal].opname == "NOT_TAKEN":
        terminal -= 1
    last = items[terminal]
    common_failure = (
        last.opname == "POP_JUMP_IF_FALSE" and offsets.get(last.jump_target) == failure
    )
    common_success = (
        last.opname == "POP_JUMP_IF_TRUE" and offsets.get(last.jump_target) == skip
    )
    if not (common_failure or common_success):
        return None
    middle = test + 1
    if items[middle].opname == "NOT_TAKEN":
        middle += 1
    branch = next(
        (i for i in range(middle, terminal) if items[i].jump_target is not None), None
    )
    if (
        branch is None
        or items[branch].opname not in {"POP_JUMP_IF_NONE", "POP_JUMP_IF_NOT_NONE"}
        or offsets.get(items[branch].jump_target) != skip
    ):
        return None
    operand = branch + 1
    if items[operand].opname == "NOT_TAKEN":
        operand += 1
    try:
        threshold = render(begin, test)
        nullable = render(middle, branch)
        predicate = render(operand, terminal)
    except (DecompilationError, IndexError):
        return None
    polarity = (
        "is None" if items[branch].opname == "POP_JUMP_IF_NONE" else "is not None"
    )
    safe = f"(not ({threshold}) or ({nullable}) {polarity} or {predicate})"
    return safe, terminal, skip, common_success
