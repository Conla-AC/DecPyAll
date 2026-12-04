"""Recognize a two-link comparison failure cleanup without reevaluating middle."""

from dataclasses import replace

from pydecall.backends.exception_common import signature
from pydecall.core.errors import DecompilationError


def chained_statement(items, offsets, swap, end, render):
    cursor = swap
    modern = (
        items[cursor].opname == "SWAP"
        and items[cursor].arg == 2
        and items[cursor + 1].opname == "COPY"
        and items[cursor + 1].arg == 2
    )
    historical = (
        items[cursor].opname == "COPY"
        and items[cursor].arg == 1
        and items[cursor + 1].opname == "ROT_THREE"
    )
    if not (modern or historical) or items[cursor + 2].opname != "COMPARE_OP":
        raise DecompilationError("Unmodeled comparison stack permutation")
    branch = cursor + 3
    if items[branch].opname == "TO_BOOL":
        branch += 1
    if items[branch].opname != "POP_JUMP_IF_FALSE":
        raise DecompilationError("Chained comparison failure branch differs")
    cleanup = offsets.get(items[branch].jump_target)
    if cleanup is None or cleanup >= end or items[cleanup].opname != "POP_TOP":
        raise DecompilationError("Chained comparison cleanup missing")
    second = branch + 1
    while second < cleanup and items[second].opname != "COMPARE_OP":
        if items[second].jump_target is not None:
            raise DecompilationError("Nonlinear chained comparator operand")
        second += 1
    if second >= cleanup:
        raise DecompilationError("Second chained comparator missing")
    final = second + 1
    if items[final].opname == "TO_BOOL":
        final += 1
    success = offsets.get(items[final].jump_target)
    if items[final].opname != "POP_JUMP_IF_TRUE" or success is None:
        raise DecompilationError("Chained comparison join differs")
    right = render(branch + 1, second)
    projected = list(items)
    normal = final + 1
    if items[normal].opname == "NOT_TAKEN":
        normal += 1
    shared = (
        normal + 1 == cleanup
        and items[normal].opname == "JUMP_FORWARD"
        and offsets.get(items[normal].jump_target) == cleanup + 1
    )
    if shared:
        erased = [normal, cleanup]
    elif normal < cleanup < success <= end and [
        signature(i) for i in items[normal:cleanup]
    ] == [signature(i) for i in items[cleanup + 1 : success]]:
        erased = range(cleanup, success)
    else:
        raise DecompilationError("Duplicated comparison failure paths differ")
    for index in erased:
        projected[index] = replace(projected[index], opname="NOP", jump_target=None)
    operators = [items[swap + 2].argrepr, items[second].argrepr]
    operators = [
        op[5:-1] if op.startswith("bool(") and op.endswith(")") else op
        for op in operators
    ]
    return tuple(projected), final, right, operators
