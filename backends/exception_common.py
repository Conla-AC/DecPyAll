"""Shared recognition helpers; final verification still compares raw bytecode."""

import textwrap
from bisect import bisect_left

from pydecall.validation.recompile import constant_key

JUMPS = {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT", "JUMP_FORWARD"}


def coalesce_not_taken_gaps(items, entries):
    """Project 3.15.0's split protection around nonthrowing NOT_TAKEN.

    The compiler added these instructions without an exception owner before
    3.15.1. Only adjacent edges to the same owner/depth may join, and only across
    these zero-stack instructions. Never change the code object's raw table.
    """
    ordered = sorted(entries, key=lambda edge: edge.start)
    executable = [item.offset for item in items if item.opname != "NOT_TAKEN"]
    result = []
    for edge in ordered:
        if result:
            previous = result[-1]
            if (
                previous.end <= edge.start
                and (previous.target, previous.depth, previous.lasti)
                == (edge.target, edge.depth, edge.lasti)
                and bisect_left(executable, previous.end)
                == bisect_left(executable, edge.start)
            ):
                result[-1] = previous._replace(end=edge.end)
                continue
        result.append(edge)
    return tuple(result)


def block(lines):
    return textwrap.indent("\n".join(lines) if lines else "pass", "    ")


def signature(instruction):
    if instruction.opname in {
        "SOURCE_BLOCK",
        "RETURN_BLOCK",
        "RAISE_BLOCK",
        "SOURCE_WITH",
        "SOURCE_ASYNC_WITH",
    }:
        return instruction.opname, tuple(instruction.argval)
    if instruction.opname in {"LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_FAST_CHECK"}:
        return "local", instruction.argval
    if instruction.opname == "LOAD_COMMON_CONSTANT":
        # This indexes the running interpreter's fixed common-constant table.
        # Keep its index rather than treating classes such as AssertionError as
        # marshal literals. Raw code and constants are still checked in full.
        return "common_constant", instruction.arg
    if instruction.opname in {"LOAD_CONST", "LOAD_SMALL_INT", "LOAD_COMMON_CONSTANT"}:
        return "constant", constant_key(instruction.argval)
    return instruction.opname, instruction.arg
