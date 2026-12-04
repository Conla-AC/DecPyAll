"""Recognize synchronous generator framing and implicit StopIteration handling."""

from dataclasses import replace

from pydecall.core.compat import zip
from pydecall.core.errors import DecompilationError


def prepare_generator(items, entries, *, eager_genexpr=False, filter_graph=False):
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
