"""Immutable list builder fragments retain dynamic expansion order."""

from __future__ import annotations

from pydecall.core.compat import dataclass


@dataclass(frozen=True, slots=True)
class Expansion:
    source: str
    constants: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class ListBuilder:
    items: tuple
    separator: str = ", "

    def parts(self):
        return tuple(
            "*" + item.source if isinstance(item, Expansion) else item
            for item in self.items
        )

    def __str__(self):
        if len(self.items) == 1 and isinstance(self.items[0], Expansion):
            constants = self.items[0].constants
            if constants is not None and len(constants) >= 3:
                return "[" + self.separator.join(constants) + "]"
        return "[" + self.separator.join(self.parts()) + "]"


def tuple_load_breaks(instructions, stop, values):
    """Preserve line boundaries in an exact, consecutive local-load tuple."""
    runs = []
    cursor = stop
    remaining = len(values)
    while remaining and cursor:
        cursor -= 1
        item = instructions[cursor]
        if item.source_line is None:
            return frozenset()
        if item.opname in {"LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_FAST_CHECK"}:
            names = (item.argval,)
        elif item.opname in {
            "LOAD_FAST_LOAD_FAST",
            "LOAD_FAST_BORROW_LOAD_FAST_BORROW",
        }:
            names = item.argval
        else:
            return frozenset()
        if (
            remaining < len(names)
            or values[remaining - len(names) : remaining] != names
        ):
            return frozenset()
        remaining -= len(names)
        runs.append((remaining, item.source_line))
    if remaining:
        return frozenset()
    return frozenset(
        offset
        for (offset, line), (_, previous) in zip(runs, runs[1:])
        if line != previous
    )
