"""Recognize single-owner augmented attribute operations with exact store pairing."""


def attribute_augment(items, begin, end, render):
    if begin + 1 >= end or items[begin + 1].opname != "LOAD_ATTR":
        return None
    load = items[begin + 1]
    if items[begin].arg != 1 or load.arg & 1:
        return None
    for index in range(begin + 2, end - 2):
        operation = items[index]
        if operation.opname == "BINARY_OP" and operation.argrepr.endswith("="):
            if (
                (items[index + 1].opname, items[index + 1].arg) != ("SWAP", 2)
                or items[index + 2].opname != "STORE_ATTR"
                or items[index + 2].argval != load.argval
            ):
                continue
            right = render(begin + 2, index)
            return load.argval, operation.argrepr, right, index + 3
        if operation.jump_target is not None or operation.opname.startswith(
            ("STORE_", "RETURN", "RAISE")
        ):
            break
    return None
