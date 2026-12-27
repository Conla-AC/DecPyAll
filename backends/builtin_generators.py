"""Recognize compiler-guarded builtin generator calls; exact verification follows."""

import dis
import types


def guarded_generator_fallback(items, copy, end):
    if copy < 1 or copy + 4 >= end:
        return None
    name = items[copy - 1]
    expected_builtin = (
        "tuple" if name.argval == "tuple" else f"<built-in function {name.argval}>"
    )
    copied, common, compared, branch = items[copy : copy + 4]
    constants = getattr(dis, "_common_constants", ())
    common_value = (
        constants[common.arg]
        if type(common.arg) is int and 0 <= common.arg < len(constants)
        else common.argval
    )
    if (
        name.opname
        not in {
            "LOAD_GLOBAL",
            "LOAD_FAST",
            "LOAD_FAST_BORROW",
            "LOAD_FAST_CHECK",
            "LOAD_DEREF",
        }
        or name.argval not in {"any", "all", "tuple"}
        or copied.opname != "COPY"
        or copied.arg != 1
        or common.opname != "LOAD_COMMON_CONSTANT"
        or common.argrepr != expected_builtin
        or name.argval == "tuple"
        and common_value is not tuple
        or compared.opname != "IS_OP"
        or compared.arg != 0
        or branch.opname != "POP_JUMP_IF_FALSE"
    ):
        return None
    offsets = {item.offset: i for i, item in enumerate(items)}
    fallback = offsets.get(branch.jump_target)
    if (
        fallback is None
        or not copy + 4 < fallback < min(end, copy + 2048)
        or items[fallback].opname != "PUSH_NULL"
    ):
        return None
    fast = [
        i.argval
        for i in items[copy + 4 : fallback]
        if i.opname == "LOAD_CONST" and isinstance(i.argval, types.CodeType)
    ]
    if (
        len(fast) != 1
        or fast[0].co_name != "<genexpr>"
        or not any(i.opname == "FOR_ITER" for i in items[copy + 4 : fallback])
    ):
        return None
    slow = next(
        (
            i.argval
            for i in items[fallback:end]
            if i.opname == "LOAD_CONST" and isinstance(i.argval, types.CodeType)
        ),
        None,
    )
    return fallback if slow is fast[0] else None
