"""Recognize stack-preserving short-circuit operand regions."""

from pydecall.core.errors import DecompilationError


def short_circuit_region(instructions, offsets, copy, end):
    """COPY 1, optional truth conversion, branch, POP_TOP, right operand."""
    cursor = copy + 1
    if cursor < end and instructions[cursor].opname == "TO_BOOL":
        cursor += 1
    if cursor >= end:
        raise DecompilationError("Incomplete short-circuit branch")
    branch = instructions[cursor]
    operator = {"POP_JUMP_IF_FALSE": "and", "POP_JUMP_IF_TRUE": "or"}.get(branch.opname)
    target = offsets.get(branch.jump_target)
    cursor += 1
    if cursor < end and instructions[cursor].opname == "NOT_TAKEN":
        cursor += 1
    if (
        operator is None
        or target is None
        or not cursor + 1 < target <= end
        or instructions[cursor].opname != "POP_TOP"
    ):
        raise DecompilationError("Unmodeled stack-copy expression graph")
    return cursor + 1, target, operator


def shared_short_circuit(instructions, offsets, begin, target, end):
    """Recognize the optimized shared POP_TOP of (a and b) or c, or its dual."""
    if target >= end or instructions[target].opname != "POP_TOP":
        return None
    cursor = target - 1
    if instructions[cursor].opname == "NOT_TAKEN":
        cursor -= 1
    cursor -= 1  # The preceding conditional branch.
    if cursor >= begin and instructions[cursor].opname == "TO_BOOL":
        cursor -= 1
    if cursor < begin or instructions[cursor].opname != "COPY":
        return None
    if instructions[cursor].arg != 1:
        return None
    right, join, operator = short_circuit_region(instructions, offsets, cursor, end)
    if right != target + 1 or join <= target:
        return None
    return cursor, right, join, operator
