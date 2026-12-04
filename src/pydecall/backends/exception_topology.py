"""Classify handler entry kinds before selecting a structural renderer."""

from pydecall.core.compat import dataclass


@dataclass(frozen=True, slots=True)
class ExceptionTopology:
    typed_targets: tuple[int, ...]
    unwind_targets: tuple[int, ...]
    protected_depths: tuple[int, ...]


def classify_exception_topology(instructions, entries):
    handlers = sorted({entry.target for entry in entries if not entry.lasti})
    typed, unwind = [], []
    for target in handlers:
        # The next handler target is a hard boundary: a later matcher cannot
        # turn an earlier finalizer into a typed handler.
        limit = next((value for value in handlers if value > target), None)
        body = [
            item
            for item in instructions
            if item.offset >= target and (limit is None or item.offset < limit)
        ]
        (
            typed if any(item.opname == "CHECK_EXC_MATCH" for item in body) else unwind
        ).append(target)
    return ExceptionTopology(
        tuple(typed),
        tuple(unwind),
        tuple(sorted({entry.depth for entry in entries if not entry.lasti})),
    )
