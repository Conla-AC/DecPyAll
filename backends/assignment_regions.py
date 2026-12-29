"""Recognize flat COPY1 assignment chains without duplicating RHS evaluation."""

import ast
from dataclasses import replace

from pydecall.core.errors import DecompilationError

_STORES = {"STORE_FAST", "STORE_NAME", "STORE_GLOBAL", "STORE_DEREF"}


def attribute_assignment_chain(items, begin, end, private_class=None):
    """Keep a single RHS and ordered local/attribute targets in a COPY1 chain."""
    targets, cursor, attributes = [], begin, False
    prefix = "_" + private_class.lstrip("_") if private_class else ""
    for _ in range(32):
        copied = cursor < end and items[cursor].opname == "COPY"
        if copied:
            if items[cursor].arg != 1:
                return None
            cursor += 1
        elif not targets:
            return None
        if cursor >= end:
            return None
        item = items[cursor]
        if item.opname in _STORES:
            name = item.argval
            if type(name) is not str or not name.isidentifier():
                return None
            cursor += 1
        elif (
            item.opname in {"LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_FAST_CHECK"}
            and cursor + 1 < end
            and items[cursor + 1].opname == "STORE_ATTR"
        ):
            owner, attribute = item.argval, items[cursor + 1].argval
            if not all(type(v) is str and v.isidentifier() for v in (owner, attribute)):
                return None
            if (
                prefix
                and attribute.startswith(prefix + "__")
                and not attribute.endswith("__")
            ):
                attribute = attribute[len(prefix) :]
            name = f"({owner}).{attribute}"
            attributes = True
            cursor += 2
        else:
            return None
        targets.append(name)
        if not copied:
            interior = {i.offset for i in items[begin + 1 : cursor]}
            if not attributes or any(
                i.jump_target in interior for i in items[:begin] + items[cursor:]
            ):
                return None
            return tuple(targets), cursor
    return None


def subscript_pair(items, begin, end, render):
    """Recover two target evaluations after both RHS values were produced."""
    targets, cursor = [], begin
    for _ in range(2):
        stop = cursor
        while stop < end and items[stop].opname != "STORE_SUBSCR":
            item = items[stop]
            if item.jump_target is not None or item.opname.startswith(
                ("STORE_", "DELETE_", "RETURN", "RAISE")
            ):
                return None
            stop += 1
        if stop == end:
            return None
        view = list(items)
        view[stop] = replace(view[stop], opname="BUILD_TUPLE", arg=2, argval=2)
        pair = render(tuple(view), cursor, stop + 1)
        node = ast.parse(pair, mode="eval").body
        if not isinstance(node, ast.Tuple) or len(node.elts) != 2:
            return None
        owner, key = (ast.get_source_segment(pair, part) for part in node.elts)
        targets.append(f"({owner})[{key}]")
        cursor = stop + 1
    return targets, cursor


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
