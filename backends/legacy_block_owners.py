"""Track explicit block ownership over normal and exceptional legacy edges."""

from pydecall.backends.exception_common import JUMPS

SETUPS = {"SETUP_WITH", "SETUP_ASYNC_WITH", "SETUP_FINALLY", "SETUP_EXCEPT"}


def block_pop_owners(items):
    offsets = {item.offset: index for index, item in enumerate(items)}
    work = [(0, ())]
    seen = set()
    owners = {}
    budget = min(1_000_000, max(1024, len(items) * 8))
    while work:
        index, stack = work.pop()
        state = (index, stack)
        if state in seen:
            continue
        seen.add(state)
        if len(seen) > budget or len(stack) > 64:
            raise ValueError("Block ownership work budget exceeded")
        item = items[index]
        if item.opname == "CALL_FINALLY":
            raise ValueError("Called finalizer ownership is not modeled")
        if item.opname in SETUPS:
            work.append((offsets[item.jump_target], stack + (-(index + 1),)))
            if index + 1 < len(items):
                work.append((index + 1, stack + (index + 1,)))
            continue
        if item.opname == "POP_BLOCK":
            if not stack or stack[-1] < 0:
                continue
            owners.setdefault(index, set()).add(stack[-1] - 1)
            stack = stack[:-1]
        elif item.opname == "POP_EXCEPT":
            if not stack or stack[-1] > 0:
                continue
            stack = stack[:-1]
        elif item.opname in {"END_FINALLY", "POP_FINALLY"} and stack and stack[-1] < 0:
            stack = stack[:-1]
        if item.opname in {"RETURN_VALUE", "RETURN_CONST", "RAISE_VARARGS", "RERAISE"}:
            continue
        if item.jump_target is not None:
            work.append((offsets[item.jump_target], stack))
        if item.opname not in JUMPS and index + 1 < len(items):
            work.append((index + 1, stack))
    return owners
