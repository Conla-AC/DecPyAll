"""Recognize iterator cleanup and compiler-duplicated return tails."""

import sys
from dataclasses import replace

from pydecall.core.errors import DecompilationError


def _return_tail_end(items, start, end):
    """Prove a straight-line load/arithmetic tail leaves one return operand."""
    depth = 0
    loads = {
        "LOAD_CONST",
        "LOAD_FAST",
        "LOAD_FAST_BORROW",
        "LOAD_FAST_CHECK",
        "LOAD_DEREF",
        "LOAD_SMALL_INT",
        "LOAD_COMMON_CONSTANT",
        "LOAD_FAST_LOAD_FAST",
        "LOAD_FAST_BORROW_LOAD_FAST_BORROW",
    }
    for cursor in range(start, end):
        item = items[cursor]
        if item.opname == "RETURN_VALUE":
            return cursor + 1 if depth == 1 else None
        if item.opname == "RETURN_CONST":
            return cursor + 1 if depth == 0 else None
        if item.opname in loads:
            if item.stack_fallthrough not in {1, 2}:
                return None
        elif item.opname == "LOAD_ATTR":
            if depth < 1 or item.stack_fallthrough != 0:
                return None
        elif item.opname == "BINARY_OP":
            if depth < 2 or item.stack_fallthrough != -1:
                return None
        else:
            return None
        depth += item.stack_fallthrough
    return None


def infinite_loop_region(items, marker, end):
    """Locate a candidate constant loop with a terminal unconditional latch."""
    begin = marker + (items[marker].opname in {"NOP", "RESUME"})
    while begin < end and items[begin].opname in {"NOP", "NOT_TAKEN"}:
        begin += 1
    if begin >= end:
        return None
    depth = 0
    starts_with_condition = False
    for item in items[begin:end]:
        if item.opname == "SOURCE_BLOCK":
            break  # A previously verified, stack-balanced statement region.
        if item.jump_target is not None:
            # A condition at the loop head belongs to the conditional-loop
            # recognizer. Do not turn a finite while into while True + break.
            if item.opname.startswith("POP_JUMP"):
                starts_with_condition = True
                break  # Validate an internal first-body condition after finding the latch.
            return None
        if item.stack_fallthrough is None:
            return None
        depth += item.stack_fallthrough
        if depth == 0 and item.opname.startswith(("STORE_", "DELETE_", "POP_TOP")):
            break
    else:
        return None
    possible_heads = {items[begin].offset} | {
        item.offset for item in items[marker:begin] if item.opname == "NOP"
    }
    latches = [
        index
        for index in range(begin, end)
        if items[index].opname == "JUMP_BACKWARD"
        and items[index].jump_target in possible_heads
    ]
    if not latches:
        return None
    first_edge = next(
        (item for item in items[begin:] if item.jump_target is not None), None
    )
    if starts_with_condition and first_edge is not None:
        if (
            not items[begin].offset
            < first_edge.jump_target
            <= items[latches[-1]].offset
        ):
            return None
    heads = {items[index].jump_target for index in latches}
    if len(heads) != 1:
        return None
    head = heads.pop()
    latch = latches[-1]
    finish = latch
    while finish > begin and items[finish - 1].opname == "EXTENDED_ARG":
        finish -= 1
    if sys.version_info[:2] >= (3, 14) and latch + 1 < end:
        tail_end = _return_tail_end(items, latch + 1, end)
        if tail_end is not None and all(
            item.opname in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
            for item in items[tail_end:end]
        ):
            # No NOP precedes this tail: preserve the conditional return in
            # the loop. Actual break tails carry their own NOP marker.
            return begin, tail_end, tail_end, head
    return begin, finish, latch + 1, head


def infinite_return_breaks(items, begin, finish):
    """Recover one shared return after NOP-marked exits from a constant loop."""
    tails = []
    for index in range(begin, finish):
        if items[index].opname != "NOP":
            continue
        tail_end = _return_tail_end(items, index + 1, finish)
        if tail_end is not None:
            tails.append((index, tail_end))
    if not tails:
        return None
    signatures = {
        tuple((i.opname, i.arg) for i in items[first + 1 : last])
        for first, last in tails
    }
    if len(signatures) != 1:
        return None
    return dict(tails), tails[0][0] + 1, tails[0][1]


def while_condition_view(items, begin, end, header, repeat):
    """Unify edges to a known loop condition and its unconditional back edge.

    This is a recognition view only. The real code and exception table are never
    changed and the reconstructed continue must reproduce the original bytecode.
    """
    view = list(items)
    for index in range(begin, end):
        item = items[index]
        if (
            item.opname in {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
            and item.jump_target == header
        ):
            view[index] = replace(item, jump_target=repeat)
    return view


def repeated_while_condition(
    items, offsets, start, terminal, backedge, *, historical=False
):
    """Compare condition copies by operands and edges, ignoring encoding padding.

    Relative jump arguments and EXTENDED_ARG counts change with body size. An
    internal short-circuit edge must still address the corresponding instruction;
    an external edge must address exactly the same exit in both copies.
    """
    padding = {"EXTENDED_ARG", "NOT_TAKEN"}
    first_end = offsets[terminal.offset]
    first = [i for i in items[start:first_end] if i.opname not in padding]
    last = backedge if historical else backedge - 1
    while last >= 0 and items[last].opname in padding:
        last -= 1
    expected_op = items[first_end].opname
    if historical:
        expected_op = {
            "POP_JUMP_IF_FALSE": "POP_JUMP_IF_TRUE",
            "POP_JUMP_IF_TRUE": "POP_JUMP_IF_FALSE",
            "POP_JUMP_IF_NONE": "POP_JUMP_IF_NOT_NONE",
            "POP_JUMP_IF_NOT_NONE": "POP_JUMP_IF_NONE",
        }.get(expected_op)
    expected_exit = items[first_end + 1 if historical else backedge + 1].offset
    if (
        not first
        or last < 0
        or items[last].opname != expected_op
        or items[last].jump_target != expected_exit
    ):
        return None
    if not historical and any(i.opname.startswith("POP_JUMP") for i in first):
        compound = _compound_condition_copy(items, start, first_end, last, backedge)
        if compound is not None:
            return compound
    cursor, positions = last, []
    while cursor > first_end and len(positions) < len(first):
        cursor -= 1
        if items[cursor].opname not in padding:
            positions.append(cursor)
    if len(positions) != len(first):
        return None
    repeat_start = positions[-1]
    while repeat_start > first_end + 1 and items[repeat_start - 1].opname in padding:
        repeat_start -= 1
    second = [items[i] for i in reversed(positions)]

    def signatures(body, branch):
        local = {item.offset: index for index, item in enumerate(body + [branch])}
        return [
            (
                item.opname,
                ("local", local[item.jump_target])
                if item.jump_target in local
                else ("exit", item.jump_target),
            )
            if item.jump_target is not None
            else (item.opname, item.arg)
            for item in body
        ]

    if signatures(first, items[first_end]) != signatures(second, items[last]):
        return None
    return repeat_start


def _compound_condition_copy(items, begin, first_end, last, backedge):
    """Match ordered operands and closed edges of optimized boolean copies.

    A repeated OR condition may invert an internal branch and add a latch jump.
    This private recognition view preserves every original instruction; only a
    full target recompilation can authorize the recovered while statement.
    """
    from pydecall.backends.exception_common import signature

    padding = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
    first = [
        i
        for i in items[begin:first_end]
        if i.opname not in padding and i.jump_target is None
    ]
    if not first:
        return None
    cursor, copied = last, []
    while cursor > first_end and len(copied) < len(first):
        cursor -= 1
        item = items[cursor]
        if item.opname not in padding and item.jump_target is None:
            copied.append(item)
    if [signature(i) for i in first] != [signature(i) for i in reversed(copied)]:
        return None
    head, exit_ = items[backedge].jump_target, items[backedge + 1].offset
    for block in (items[begin : first_end + 1], items[cursor : backedge + 1]):
        local = {i.offset for i in block}
        if any(
            i.jump_target is not None and i.jump_target not in local | {head, exit_}
            for i in block
        ):
            return None
        if any(
            i.opname.startswith(("STORE_", "DELETE_", "RETURN", "RAISE")) for i in block
        ):
            return None
    return cursor


def iterator_return_cleanup(items, begin, end):
    """Match all live iterator slots beneath a returned expression."""
    width = 3 if sys.version_info[:2] >= (3, 15) else 2
    cursor, count = begin, 0
    while cursor + width < end:
        item = items[cursor]
        if not (
            item.opname == "ROT_TWO"
            and width == 2
            or item.opname == "SWAP"
            and item.arg == width
        ) or any(i.opname != "POP_TOP" for i in items[cursor + 1 : cursor + width]):
            break
        cursor += width
        count += 1
    if not count or cursor >= end or items[cursor].opname != "RETURN_VALUE":
        return None
    active = sum(
        item.opname == "FOR_ITER"
        and item.offset < items[begin].offset < item.jump_target
        for item in items[:begin]
    )
    return cursor if active == count else None


def iterator_constant_return_cleanup(items, begin, end):
    """Prove iterator disposal before a constant return with no value on top."""
    cursor = begin
    while cursor < end and items[cursor].opname in {"POP_TOP", "POP_ITER"}:
        cursor += 1
    if cursor == begin or cursor >= end:
        return None
    if items[cursor].opname == "RETURN_CONST":
        terminal = cursor
    elif (
        cursor + 1 < end
        and items[cursor].opname in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
        and items[cursor + 1].opname == "RETURN_VALUE"
    ):
        terminal = cursor + 1
    else:
        return None
    owners = [
        item
        for item in items[:begin]
        if item.opname == "FOR_ITER"
        and item.offset < items[begin].offset < item.jump_target
    ]
    width = 2 if sys.version_info[:2] >= (3, 15) else 1
    return cursor if len(owners) * width == cursor - begin and terminal < end else None


def normal_for_exit(instructions, stop: int, end: int) -> int:
    """3.13 separates iterator disposal (POP_TOP) from END_FOR."""
    if instructions[stop].opname != "END_FOR":
        return stop  # Before 3.12, FOR_ITER itself disposes of an exhausted iterator.
    return (
        stop + 2
        if stop + 1 < end and instructions[stop + 1].opname in {"POP_TOP", "POP_ITER"}
        else stop + 1
    )


def for_break_regions(
    instructions, offsets, start: int, stop: int, end: int, *, outer_loop_head=None
):
    """Map proven iterator-cleanup exits to break; retain a separate else region.

    Only exact duplicated instruction tails or explicit forward exits are accepted.
    Nested for loops own their own iterator cleanup and are skipped here.
    """
    breaks = {}
    joins = set()
    iterator_headers = None
    exit_owners = None

    def same_owners(candidate):
        nonlocal iterator_headers, exit_owners
        if iterator_headers is None:
            iterator_headers = tuple(
                item for item in instructions if item.opname == "FOR_ITER"
            )

        def owners_at(index):
            return frozenset(
                owner.offset
                for owner in iterator_headers
                if owner.offset < instructions[index].offset < owner.jump_target
            )

        if exit_owners is None:
            exit_owners = owners_at(normal_for_exit(instructions, stop, end))
        return owners_at(candidate) == exit_owners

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
            returned = iterator_return_cleanup(instructions, index - 1, stop)
            if returned is not None:
                index = returned + 1
                continue
            index += 1
            continue
        cleanup_end = index + 1
        while cleanup_end < stop and instructions[cleanup_end].opname == "POP_TOP":
            cleanup_end += 1
        if cleanup_end >= stop:
            break
        # A discarded statement result can be immediately followed by the
        # iterator cleanup (e.g. cache.add(x); return True). Only the final
        # iterator-width pops may describe this loop's break, never the value
        # of that call while it is still on the expression stack.
        width = 2 if sys.version_info[:2] >= (3, 15) else 1
        if item.opname == "POP_TOP" and cleanup_end - index > width:
            index += 1
            continue
        jump = cleanup_end
        while jump < stop and instructions[jump].opname == "EXTENDED_ARG":
            jump += 1
        if jump == stop:
            break
        following = instructions[jump]
        if (
            following.opname == "JUMP_BACKWARD"
            and following.jump_target == outer_loop_head
        ):
            owner = offsets.get(outer_loop_head)
            while (
                owner is not None
                and owner < len(instructions)
                and instructions[owner].opname == "EXTENDED_ARG"
            ):
                owner += 1
            exit_index = normal_for_exit(instructions, stop, end)
            latch = exit_index
            while (
                latch <= end
                and latch < len(instructions)
                and instructions[latch].opname == "EXTENDED_ARG"
            ):
                latch += 1
            immediate_latch = (
                latch <= end
                and latch < len(instructions)
                and instructions[latch].opname == "JUMP_BACKWARD"
                and instructions[latch].jump_target == outer_loop_head
            )
            if (
                owner is not None
                and owner < len(instructions)
                and instructions[owner].opname == "FOR_ITER"
                and (
                    offsets.get(instructions[owner].jump_target) == end
                    or immediate_latch
                    and offsets.get(instructions[owner].jump_target) == latch + 1
                )
            ):
                breaks[index] = jump + 1
                joins.add(end)
                index = jump + 1
                continue
        if following.opname == "JUMP_FORWARD":
            join = offsets.get(following.jump_target)
            if (
                join is not None
                and normal_for_exit(instructions, stop, end) <= join <= end
            ):
                breaks[index] = jump + 1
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
                        and same_owners(candidate)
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
    instructions,
    offsets,
    start: int,
    stop: int,
    exit_index: int,
    end: int,
    *,
    conditional=False,
):
    """Recognize direct exits and NOP-marked duplicated return tails in while."""
    breaks = {}
    joins = set()

    def exit_join(destination):
        join = offsets.get(destination)
        if conditional and join is not None and join >= exit_index:
            while join < end and instructions[join].opname in {
                "NOP",
                "NOT_TAKEN",
                "EXTENDED_ARG",
            }:
                join += 1
        return join

    for index in range(start, stop):
        item = instructions[index]
        if conditional and item.opname.startswith("POP_JUMP"):
            join = exit_join(item.jump_target)
            if join is not None and exit_index <= join <= end:
                breaks[index] = index + 1
                joins.add(join)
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
            join = exit_join(item.jump_target)
            if join is not None and exit_index <= join <= end:
                breaks[index] = index + 1
                joins.add(join)
        elif item.opname == "NOP":
            tail_end = index + 1
            while tail_end < stop and instructions[tail_end].opname in {
                "LOAD_CONST",
                "LOAD_FAST",
                "LOAD_FAST_CHECK",
                "LOAD_DEREF",
                "LOAD_ATTR",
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
