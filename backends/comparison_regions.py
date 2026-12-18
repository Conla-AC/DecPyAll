"""Recover short-circuit comparison chains without reevaluating any operand."""

from dataclasses import replace

from pydecall.backends.exception_common import signature
from pydecall.core.errors import DecompilationError

_PADDING = {"EXTENDED_ARG", "NOT_TAKEN"}


def _duplicates_middle(items, cursor, end):
    if cursor + 1 >= end:
        return False
    first, second = items[cursor : cursor + 2]
    return (first.opname, first.arg, second.opname, second.arg) == (
        "SWAP",
        2,
        "COPY",
        2,
    ) or (first.opname, first.arg, second.opname) == ("COPY", 1, "ROT_THREE")


def chained_statement(items, offsets, swap, end, render):
    cursor = swap
    cleanup = None
    operators, operands = [], []
    while True:
        if cleanup is not None:
            operand_start = cursor
            while cursor < cleanup and items[cursor].opname not in {
                "SWAP",
                "COPY",
                "COMPARE_OP",
            }:
                if items[cursor].jump_target is not None:
                    raise DecompilationError("Nonlinear chained comparator operand")
                cursor += 1
            if cursor == cleanup:
                raise DecompilationError("Final chained comparator missing")
            operands.append(render(operand_start, cursor))
        duplicated = _duplicates_middle(items, cursor, end)
        if duplicated:
            cursor += 2
        if (
            (not duplicated and not operands)
            or cursor >= end
            or items[cursor].opname != "COMPARE_OP"
        ):
            raise DecompilationError("Unmodeled comparison stack permutation")
        operator = items[cursor].argrepr
        if operator.startswith("bool(") and operator.endswith(")"):
            operator = operator[5:-1]
        operators.append(operator)
        branch = cursor + 1
        if branch < end and items[branch].opname == "TO_BOOL":
            branch += 1
        if branch >= end:
            raise DecompilationError("Chained comparison branch missing")
        condition = items[branch]
        target = offsets.get(condition.jump_target)
        if not duplicated:
            break
        if (
            condition.opname != "POP_JUMP_IF_FALSE"
            or target is None
            or not branch < target < end
            or items[target].opname != "POP_TOP"
            or (cleanup is not None and cleanup != target)
        ):
            raise DecompilationError("Chained comparison cleanup differs")
        cleanup = target
        cursor = branch + 1
        while cursor < cleanup and items[cursor].opname in _PADDING:
            cursor += 1

    normal = branch + 1
    while normal < cleanup and items[normal].opname in _PADDING:
        normal += 1
    if not normal < cleanup or target is None or not cleanup < target <= end:
        raise DecompilationError("Chained comparison join differs")
    if condition.opname == "POP_JUMP_IF_TRUE":
        shared = (
            normal + 1 == cleanup
            and items[normal].opname == "JUMP_FORWARD"
            and offsets.get(items[normal].jump_target) == cleanup + 1
        )
        if shared:
            erased = (normal, cleanup)
        elif [signature(i) for i in items[normal:cleanup]] == [
            signature(i) for i in items[cleanup + 1 : target]
        ]:
            erased = range(cleanup, target)
        else:
            raise DecompilationError("Duplicated comparison failure paths differ")
    elif (
        condition.opname == "POP_JUMP_IF_FALSE"
        and normal + 1 == cleanup
        and items[normal].opname == "JUMP_FORWARD"
    ):
        success = offsets.get(items[normal].jump_target)
        if success is None or not cleanup + 1 < success <= target:
            raise DecompilationError("Comparison success edge differs")
        failure = items[cleanup + 1 : success]
        shared = (
            len(failure) == 1
            and failure[0].opname == "JUMP_FORWARD"
            and failure[0].jump_target == condition.jump_target
        )
        if not shared:
            duplicate = items[target : target + len(failure)]
            if (
                target + len(failure) > end
                or failure[-1].opname
                not in {"RAISE_VARARGS", "RETURN_VALUE", "RETURN_CONST"}
                or any(i.jump_target is not None for i in failure + duplicate)
                or [signature(i) for i in failure] != [signature(i) for i in duplicate]
            ):
                raise DecompilationError("Duplicated comparison failure paths differ")
        erased = range(normal, success)
    else:
        raise DecompilationError("Chained comparison join differs")

    erased = set(erased)
    erased_offsets = {items[i].offset for i in erased}
    # The cleanup block belongs to the earlier comparisons alone.
    if any(
        item.jump_target in erased_offsets
        for i, item in enumerate(items)
        if i not in erased and not swap <= i < branch
    ):
        raise DecompilationError("Comparison cleanup has another predecessor")
    projected = list(items)
    for index in erased:
        projected[index] = replace(projected[index], opname="NOP", jump_target=None)
    return tuple(projected), branch, operators, operands
