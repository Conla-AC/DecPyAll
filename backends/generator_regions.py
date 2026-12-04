"""Recognize synchronous generator framing and implicit StopIteration handling."""

import sys
from dataclasses import replace

from pydecall.core.compat import zip
from pydecall.core.errors import DecompilationError

ASYNC_RETURN = "ASYNC_GENERATOR_BARE_RETURN"


def prepare_async_generator(items, entries):
    """Validate synchronous yields in an async-generator suspension frame."""
    return project_async_generator_yields(
        prepare_generator(items, entries, async_generator=True)
    )


def project_async_generator_yields(items):
    """Distinguish user yields after await/framing protocols were validated."""
    projected = list(items)
    for index, item in enumerate(items):
        wrapped = item.opname == "ASYNC_GEN_WRAP" or (
            item.opname == "CALL_INTRINSIC_1" and item.arg == 4
        )
        if wrapped:
            if index + 1 >= len(items) or items[index + 1].opname != "YIELD_VALUE":
                raise DecompilationError("Async generator wrapper has no yield")
            projected[index] = replace(projected[index], opname="NOP")
        elif item.opname == "YIELD_VALUE":
            if sys.version_info[:2] < (3, 11):
                # Earlier async-generator frames wrap yielded values implicitly.
                continue
            previous = items[index - 1] if index else None
            if previous is None or not (
                previous.opname == "ASYNC_GEN_WRAP"
                or previous.opname == "CALL_INTRINSIC_1"
                and previous.arg == 4
            ):
                raise DecompilationError("Async generator await-yield not modeled")
        elif item.opname == "RETURN_CONST":
            if item.argval is not None:
                raise DecompilationError("Async generator returns a value")
            projected[index] = replace(projected[index], argrepr=ASYNC_RETURN)
        elif item.opname == "RETURN_VALUE":
            previous = items[index - 1] if index else None
            if (
                previous is None
                or previous.opname not in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
                or previous.argval is not None
            ):
                raise DecompilationError("Async generator terminal value is not None")
            projected[index - 1] = replace(projected[index - 1], opname="NOP")
            projected[index] = replace(
                projected[index],
                opname="RETURN_CONST",
                argval=None,
                argrepr=ASYNC_RETURN,
            )
    return tuple(projected)


def prepare_generator(
    items, entries, *, eager_genexpr=False, filter_graph=False, async_generator=False
):
    if sys.version_info[:2] < (3, 11):
        if (
            entries
            or not items
            or items[-1].opname
            not in {
                "RETURN_VALUE",
                "RERAISE",
                "END_FINALLY",
            }
        ):
            raise DecompilationError("Historical generator framing differs")
        if sys.version_info[:2] == (3, 10):
            if items[0].opname != "GEN_START" or items[0].arg != (
                2 if async_generator else 0
            ):
                raise DecompilationError("Historical generator entry kind differs")
            return (replace(items[0], opname="NOP"),) + tuple(items[1:])
        return tuple(items)
    prefix = 1 if items[0].opname == "COPY_FREE_VARS" else 0
    wrapper_depth = 0
    if eager_genexpr:
        if (
            items[prefix].opname != "RESUME"
            or items[prefix].arg != 4
            or items[prefix + 1].opname != "LOAD_FAST"
            or items[prefix + 1].argval != ".0"
            or items[prefix + 2].opname != "GET_ITER"
        ):
            raise DecompilationError("Eager generator iterator entry differs")
        prefix += 3
        wrapper_depth = 2
    if [(i.opname, i.arg) for i in items[prefix : prefix + 3]] != [
        ("RETURN_GENERATOR", None),
        ("POP_TOP", None),
        ("RESUME", 0),
    ]:
        raise DecompilationError("Generator prologue shape not modeled")
    ordered = sorted(entries, key=lambda entry: entry.start)
    if not ordered:
        if items[-1].opname not in {"RETURN_VALUE", "RETURN_CONST"} or any(
            item.opname == "CALL_INTRINSIC_1" and item.arg == 3 for item in items
        ):
            raise DecompilationError("Generator wrapper has no protection table")
        projected = list(items)
        for index in [prefix, prefix + 1]:
            projected[index] = replace(projected[index], opname="NOP")
        return tuple(projected)
    if (
        not ordered
        or any(
            e.depth != wrapper_depth or not e.lasti or e.target != items[-2].offset
            for e in ordered
        )
        or ordered[0].start != items[prefix + 2].offset
        or ordered[-1].end != items[-2].offset
        or [(i.opname, i.arg) for i in items[-2:]]
        != [("CALL_INTRINSIC_1", 3), ("RERAISE", 1)]
    ):
        raise DecompilationError("Generator exception/resume graph not modeled")
    for left, right in zip(ordered, ordered[1:], strict=False):
        allowed = {"NOT_TAKEN", "EXTENDED_ARG"}
        if filter_graph:
            allowed |= {"JUMP_BACKWARD", "POP_JUMP_IF_TRUE", "POP_JUMP_IF_FALSE"}
        if left.end > right.start or any(
            item.opname not in allowed
            for item in items
            if left.end <= item.offset < right.start
        ):
            raise DecompilationError("Generator wrapper has executable coverage gap")
    projected = list(items)
    for index in [prefix, prefix + 1, len(items) - 2, len(items) - 1]:
        projected[index] = replace(projected[index], opname="NOP")
    return tuple(projected)
