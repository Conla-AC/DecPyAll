"""Recognize flat COPY1 assignment chains without duplicating RHS evaluation."""

from dataclasses import replace

from pydecall.core.errors import DecompilationError

_STORES = {"STORE_FAST", "STORE_NAME", "STORE_GLOBAL", "STORE_DEREF"}


def parallel_assignment(items, begin, end, count):
    names, cursor, projected = [], begin, list(items)
    while len(names) < count and cursor < end:
        item = items[cursor]
        if item.opname in _STORES:
            names.append(item.argval)
            cursor += 1
        elif item.opname == "STORE_FAST_STORE_FAST":
            names.extend(item.argval)
            cursor += 1
        elif item.opname == "STORE_FAST_LOAD_FAST" and len(names) + 1 == count:
            names.append(item.argval[0])
            projected[cursor] = replace(item, opname="LOAD_FAST", argval=item.argval[1])
        else:
            return None
    if len(names) != count or any(
        type(name) is not str or not name.isidentifier() for name in names
    ):
        return None
    return tuple(names[::-1]), cursor, tuple(projected)


def assignment_chain(items, begin, end):
    if begin + 1 >= end or items[begin + 1].opname not in _STORES | {
        "STORE_FAST_STORE_FAST"
    }:
        return None
    names, cursor = [], begin
    while cursor < end and items[cursor].opname == "COPY":
        if items[cursor].arg != 1:
            raise DecompilationError("Assignment copy depth differs")
        cursor += 1
        if items[cursor].opname == "STORE_FAST_STORE_FAST":
            names.extend(items[cursor].argval)
            cursor += 1
            break
        if items[cursor].opname not in _STORES:
            raise DecompilationError("Assignment chain target not modeled")
        names.append(items[cursor].argval)
        cursor += 1
        if cursor < end and items[cursor].opname in _STORES:
            names.append(items[cursor].argval)
            cursor += 1
            break
        if cursor >= end or items[cursor].opname != "COPY":
            return None
    if len(names) < 2 or any(
        type(name) is not str or not name.isidentifier() for name in names
    ):
        raise DecompilationError("Invalid assignment chain names")
    return tuple(names), cursor
