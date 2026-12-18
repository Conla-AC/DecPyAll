"""Recover flat unpack targets in compiler evaluation order."""

from dataclasses import replace

from pydecall.core.errors import DecompilationError

_LOCAL_LOADS = {"LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_FAST_BORROW"}


def _attribute(owner, name, private_class):
    if not all(type(value) is str and value.isidentifier() for value in (owner, name)):
        raise DecompilationError("Invalid unpack attribute target")
    prefix = "_" + private_class.lstrip("_") if private_class else ""
    if prefix and name.startswith(prefix + "__") and not name.endswith("__"):
        name = name[len(prefix) :]
    return f"{owner}.{name}"


def loop_binding(items, begin, end, *, private_class=None):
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
            if len(names) + 1 == count:
                projected[cursor] = replace(
                    item, opname="LOAD_FAST", argval=item.argval[1]
                )
            elif cursor + 1 < end and items[cursor + 1].opname == "STORE_ATTR":
                if type(added[0]) is not str or not added[0].isidentifier():
                    raise DecompilationError("Invalid unpack target name")
                names.extend(
                    (
                        added[0],
                        _attribute(
                            item.argval[1], items[cursor + 1].argval, private_class
                        ),
                    )
                )
                cursor += 2
                continue
            else:
                raise DecompilationError("Loop binding crosses a fused body load")
        elif (
            item.opname in _LOCAL_LOADS
            and cursor + 1 < end
            and items[cursor + 1].opname == "STORE_ATTR"
        ):
            names.append(
                _attribute(item.argval, items[cursor + 1].argval, private_class)
            )
            cursor += 2
            continue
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
