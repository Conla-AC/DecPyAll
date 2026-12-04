"""Render import binding regions without importing target modules."""

from pydecall.core.errors import DecompilationError

_STORES = {"STORE_NAME", "STORE_FAST", "STORE_GLOBAL", "STORE_DEREF"}


def render_import(items, start, end, level, fromlist):
    name = items[start].argval
    if type(level) is not int or level < 0 or not isinstance(name, str):
        raise DecompilationError("Invalid import metadata")
    if name and not all(part.isidentifier() for part in name.split(".")):
        raise DecompilationError("Invalid import module name")
    cursor = start + 1
    if fromlist is None:
        if level:
            raise DecompilationError("Relative plain import is not modeled")
        components = []
        while cursor < end and items[cursor].opname == "IMPORT_FROM":
            components.append(items[cursor].argval)
            cursor += 1
        if cursor >= end or items[cursor].opname not in _STORES:
            raise DecompilationError("Import binding not modeled")
        alias = items[cursor].argval
        cursor += 1
        if components:
            if components != name.split(".")[1:] or items[cursor].opname != "POP_TOP":
                raise DecompilationError("Dotted import traversal differs")
            cursor += 1
        default = name.split(".")[0]
        suffix = " as " + alias if components or alias != default else ""
        return "import " + name + suffix, cursor
    if type(fromlist) is not tuple or not fromlist:
        raise DecompilationError("Invalid from-import list")
    if fromlist == ("*",):
        if cursor >= end:
            raise DecompilationError("Star-import operation is missing")
        operation = items[cursor]
        if operation.opname == "IMPORT_STAR":
            cursor += 1
        elif (
            operation.opname == "CALL_INTRINSIC_1"
            and operation.argrepr == "INTRINSIC_IMPORT_STAR"
            and cursor + 1 < end
            and items[cursor + 1].opname == "POP_TOP"
        ):
            cursor += 2
        else:
            raise DecompilationError("Star-import operation differs")
        return "from " + "." * level + name + " import *", cursor
    bindings = []
    for symbol in fromlist:
        if (
            not isinstance(symbol, str)
            or not symbol.isidentifier()
            or cursor + 1 >= end
            or items[cursor].opname != "IMPORT_FROM"
            or items[cursor].argval != symbol
            or items[cursor + 1].opname not in _STORES
        ):
            raise DecompilationError("From-import binding differs")
        alias = items[cursor + 1].argval
        bindings.append(symbol + (" as " + alias if alias != symbol else ""))
        cursor += 2
    if cursor >= end or items[cursor].opname != "POP_TOP":
        raise DecompilationError("From-import module cleanup missing")
    return "from " + "." * level + name + " import " + ", ".join(bindings), cursor + 1
