"""Parse local/name unpack bindings without consuming loop-body operations."""

from dataclasses import replace

from pydecall.core.errors import DecompilationError


def loop_binding(items, begin, end):
    cursor, count, unpacked = begin, 1, False
    if items[cursor].opname == "UNPACK_SEQUENCE":
        count, unpacked = items[cursor].arg, True
        cursor += 1
    if type(count) is not int or not 1 <= count <= 2 * (end - cursor):
        raise DecompilationError("Loop unpack count exceeds binding region")
    names, projected = [], list(items)
    while len(names) < count and cursor < end:
        item = items[cursor]
        if item.opname in {"STORE_FAST", "STORE_NAME"}:
            added = (item.argval,)
            cursor += 1
        elif item.opname == "STORE_FAST_STORE_FAST":
            added = item.argval
            cursor += 1
        elif item.opname == "STORE_FAST_LOAD_FAST":
            added = (item.argval[0],)
            projected[cursor] = replace(item, opname="LOAD_FAST", argval=item.argval[1])
            if len(names) + 1 != count:
                raise DecompilationError("Loop binding crosses a fused body load")
        else:
            raise DecompilationError("Loop target binding shape not modeled")
        if not isinstance(added, tuple) or any(
            type(name) is not str or not name.isidentifier() for name in added
        ):
            raise DecompilationError("Invalid loop binding names")
        names.extend(added)
    if len(names) != count:
        raise DecompilationError("Fused loop binding operand count differs")
    target = ", ".join(names)
    if unpacked:
        target = "(" + target + ("," if count == 1 else "") + ")"
    return tuple(projected), cursor, target
