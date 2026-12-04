"""Small compatibility shims for isolated Python 3.9/3.10 target workers."""

import builtins
import dataclasses
import sys
from itertools import zip_longest


def dataclass(cls=None, *, slots=False, **options):
    if sys.version_info >= (3, 10):
        options["slots"] = slots
    decorate = dataclasses.dataclass(**options)
    return decorate(cls) if cls is not None else decorate


def zip(*iterables, strict=False):
    if sys.version_info >= (3, 10):
        return builtins.zip(*iterables, strict=strict)
    if not strict:
        return builtins.zip(*iterables)
    sentinel = object()

    def checked():
        for values in zip_longest(*iterables, fillvalue=sentinel):
            if any(value is sentinel for value in values):
                raise ValueError("zip() arguments have different lengths")
            yield values

    return checked()
