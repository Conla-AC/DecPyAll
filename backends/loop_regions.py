"""Recognize iterator cleanup and compiler-duplicated return tails."""

from pydecall.core.errors import DecompilationError


def normal_for_exit(instructions, stop: int, end: int) -> int:
    """3.13 separates iterator disposal (POP_TOP) from END_FOR."""
    if instructions[stop].opname != "END_FOR":
        return stop  # Before 3.12, FOR_ITER itself disposes of an exhausted iterator.
    return (
        stop + 2
        if stop + 1 < end and instructions[stop + 1].opname in {"POP_TOP", "POP_ITER"}
        else stop + 1
    )


def for_break_regions(instructions, offsets, start: int, stop: int, end: int):
    """Map proven iterator-cleanup exits to break; retain a separate else region.

    Only exact duplicated instruction tails or explicit forward exits are accepted.
    Nested for loops own their own iterator cleanup and are skipped here.
    """
    breaks = {}
    joins = set()
    index = start
    while index < stop:
        item = instructions[index]
        if item.opname == "FOR_ITER":
            nested_stop = offsets.get(item.jump_target)
            if nested_stop is None or not index < nested_stop < stop:
                raise DecompilationError("Nested loop crosses iterator region")
            index = normal_for_exit(instructions, nested_stop, stop)
            continue
        if item.opname not in {"POP_TOP", "REGION_BREAK_EXIT"} or index + 1 >= stop:
            index += 1
            continue
        if index > start and (
            instructions[index - 1].opname == "ROT_TWO"
            or (
                instructions[index - 1].opname == "SWAP"
                and instructions[index - 1].arg in {2, 3}
            )
        ):
            # A return value remains above the iterator. Its disposal cannot
            # become a break merely because RETURN_VALUE also occurs later.
            width = (
                instructions[index - 1].arg
                if instructions[index - 1].opname == "SWAP"
                else 2
            )
            if (
                index + width - 1 < stop
                and all(
                    i.opname == "POP_TOP"
                    for i in instructions[index : index + width - 1]
                )
                and instructions[index + width - 1].opname == "RETURN_VALUE"
            ):
                index += width - 1
                continue
            index += 1
            continue
        cleanup_end = index + 1
        while cleanup_end < stop and instructions[cleanup_end].opname == "POP_TOP":
            cleanup_end += 1
        if cleanup_end >= stop:
            break
        following = instructions[cleanup_end]
        if following.opname == "JUMP_FORWARD":
            join = offsets.get(following.jump_target)
            if (
                join is not None
                and normal_for_exit(instructions, stop, end) <= join < end
            ):
                breaks[index] = cleanup_end + 1
                joins.add(join)
        else:
            # Optimize only straight return tails. Never match arbitrary statements
            # or jump-bearing code as if they were a compiler-duplicated epilogue.
            tail_end = cleanup_end
            while tail_end < stop and instructions[tail_end].opname in {
                "LOAD_CONST",
                "LOAD_FAST",
                "LOAD_FAST_CHECK",
                "LOAD_DEREF",
                "LOAD_FAST_BORROW",
                "LOAD_SMALL_INT",
                "LOAD_COMMON_CONSTANT",
                "RETURN_VALUE",
                "RETURN_CONST",
            }:
                if instructions[tail_end].opname in {"RETURN_VALUE", "RETURN_CONST"}:
                    signature = [
                        (i.opcode, i.arg)
                        for i in instructions[cleanup_end : tail_end + 1]
                    ]
                    matches = [
                        candidate
                        for candidate in range(
                            normal_for_exit(instructions, stop, end),
                            end - len(signature) + 1,
                        )
                        if [
                            (i.opcode, i.arg)
                            for i in instructions[
                                candidate : candidate + len(signature)
                            ]
                        ]
                        == signature
                    ]
                    if len(matches) == 1:
                        breaks[index] = tail_end + 1
                        joins.add(matches[0])
                    break
                tail_end += 1
        index = cleanup_end
    if len(joins) > 1:
        raise DecompilationError("Iterator breaks do not share one verified join")
    return breaks, next(iter(joins), normal_for_exit(instructions, stop, end))


def while_break_regions(
    instructions, offsets, start: int, stop: int, exit_index: int, end: int
):
    """Recognize direct exits and NOP-marked duplicated return tails in while."""
    breaks = {}
    joins = set()
    for index in range(start, stop):
        item = instructions[index]
        if (
            item.opname == "RETURN_CONST"
            and item.argval is None
            and exit_index < len(instructions)
            and exit_index > stop
            and instructions[exit_index].opname == "RETURN_CONST"
            and instructions[exit_index].argval is None
            and instructions[exit_index - 1].opname == "RETURN_CONST"
            and instructions[exit_index - 1].argval is None
        ):
            breaks[index] = index + 1
            joins.add(exit_index)
        if item.opname == "JUMP_FORWARD":
            join = offsets.get(item.jump_target)
            if join is not None and exit_index <= join < end:
                breaks[index] = index + 1
                joins.add(join)
        elif item.opname == "NOP":
            tail_end = index + 1
            while tail_end < stop and instructions[tail_end].opname in {
                "LOAD_CONST",
                "LOAD_FAST",
                "LOAD_FAST_CHECK",
                "LOAD_DEREF",
                "LOAD_FAST_BORROW",
                "LOAD_SMALL_INT",
                "LOAD_COMMON_CONSTANT",
                "RETURN_VALUE",
                "RETURN_CONST",
            }:
                if instructions[tail_end].opname in {"RETURN_VALUE", "RETURN_CONST"}:
                    signature = [
                        (i.opcode, i.arg)
                        for i in instructions[index + 1 : tail_end + 1]
                    ]
                    matches = [
                        candidate
                        for candidate in range(exit_index, end - len(signature) + 1)
                        if [
                            (i.opcode, i.arg)
                            for i in instructions[
                                candidate : candidate + len(signature)
                            ]
                        ]
                        == signature
                    ]
                    if (
                        not matches
                        and exit_index == end
                        and exit_index + len(signature) <= len(instructions)
                        and [
                            (i.opcode, i.arg)
                            for i in instructions[
                                exit_index : exit_index + len(signature)
                            ]
                        ]
                        == signature
                    ):
                        matches = [exit_index]
                    if len(matches) == 1:
                        breaks[index] = tail_end + 1
                        joins.add(matches[0])
                    break
                tail_end += 1
    if len(joins) > 1:
        raise DecompilationError("While breaks do not share one verified join")
    return breaks, next(iter(joins), exit_index)
