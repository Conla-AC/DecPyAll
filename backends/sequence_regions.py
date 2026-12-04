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
