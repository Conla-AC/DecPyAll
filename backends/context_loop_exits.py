"""Prove fallthrough parent exit copies that resume a specific owned iterator."""

from pydecall.backends.context_exits import PADDING, normal_exit_end
from pydecall.backends.exception_common import JUMPS


def parent_loop_exit_ranges(items, offsets, cursor, depth, levels, loop_head):
    if loop_head is None:
        return ()
    ranges = []
    try:
        for level in range(levels):
            while items[cursor].opname in PADDING:
                cursor += 1
            begin = cursor
            cursor = normal_exit_end(items, cursor, depth)
            while items[cursor].opname in PADDING:
                cursor += 1
            if items[cursor].opname in JUMPS:
                target = items[cursor].jump_target
                ranges.append((begin, cursor + 1))
                if level + 1 == levels:
                    seen = set()
                    while target != loop_head and target not in seen:
                        seen.add(target)
                        jump = offsets[target]
                        while items[jump].opname in PADDING:
                            jump += 1
                        if (
                            items[jump].opname not in JUMPS
                            or items[jump].stack_fallthrough != 0
                        ):
                            return ()
                        target = items[jump].jump_target
                    return tuple(ranges[:1]) if target == loop_head else ()
                cursor = offsets[target]
            else:
                ranges.append((begin, cursor))
        return ()
    except (ValueError, KeyError, IndexError):
        return ()
