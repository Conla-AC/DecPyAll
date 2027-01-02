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
    breaks: frozenset[int] = frozenset()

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
        return (
            "["
            + "".join(
                ((",\n" if i in self.breaks else self.separator) if i else "") + part
                for i, part in enumerate(self.parts())
            )
            + "]"
        )


def call_load_breaks(instructions, stop, values):
    """Retain unfused local pairs across simple argument expression boundaries.

    Match the actual argument values back to a bounded suffix of local/constant
    loads and plain attribute chains. Calls, branches and stack mutations are
    deliberately outside this recognizer; they retain the normal rendering.
    """
    spans = []
    cursor = stop
    remaining = len(values)
    budget = 256
    while remaining and cursor and budget:
        budget -= 1
        cursor -= 1
        last = cursor
        item = instructions[cursor]
        attributes = []
        while item.opname == "LOAD_ATTR" and not (item.arg & 1):
            if not cursor or not budget:
                return frozenset()
            attributes.append(item.argval)
            cursor -= 1
            budget -= 1
            item = instructions[cursor]
        if item.opname in {"LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_FAST_CHECK"}:
            names = (item.argval,)
        elif (
            item.opname in {"LOAD_FAST_LOAD_FAST", "LOAD_FAST_BORROW_LOAD_FAST_BORROW"}
            and not attributes
        ):
            names = item.argval
        elif (
            item.opname in {"LOAD_CONST", "LOAD_SMALL_INT", "LOAD_COMMON_CONSTANT"}
            and not attributes
        ):
            names = (repr(item.argval),)
        else:
            return frozenset()
        if attributes:
            value = names[0]
            for attribute in reversed(attributes):
                value = f"({value}).{attribute}"
            names = (value,)
        if (
            remaining < len(names)
            or values[remaining - len(names) : remaining] != names
        ):
            return frozenset()
        remaining -= len(names)
        spans.append((remaining, cursor, last))
    if remaining:
        return frozenset()
    local = {
        "LOAD_FAST",
        "LOAD_FAST_BORROW",
        "LOAD_FAST_CHECK",
        "LOAD_FAST_LOAD_FAST",
        "LOAD_FAST_BORROW_LOAD_FAST_BORROW",
    }
    return frozenset(
        offset
        for (offset, start, _), (_, _, previous) in zip(spans, spans[1:])
        if instructions[start].opname in local
        and instructions[previous].opname in local
        and instructions[start].source_line is not None
        and instructions[previous].source_line is not None
        and instructions[start].source_line != instructions[previous].source_line
    )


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
