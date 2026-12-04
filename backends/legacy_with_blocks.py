"""Recover 3.8–3.10 block-stack contexts from proven cleanup permutations."""

import sys
from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, signature
from pydecall.backends.loop_bindings import loop_binding
from pydecall.backends.loop_regions import iterator_return_cleanup
from pydecall.core.errors import DecompilationError

PADDING = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
SETUPS = {"SETUP_WITH", "SETUP_ASYNC_WITH", "SETUP_FINALLY", "SETUP_EXCEPT"}


def _await(items, cursor, stop):
    if items[cursor].opname != "SOURCE_AWAIT" or items[cursor].argval is not None:
        raise ValueError("Block context await differs")
    cursor += 1
    while cursor < stop and items[cursor].opname in PADDING:
        cursor += 1
    return cursor


def _cleanup_38(items, cursor, end, asynchronous, terminal):
    if items[cursor].opname != "WITH_CLEANUP_START":
        raise ValueError("Historical exit invocation is missing")
    cursor += 1
    if asynchronous:
        cursor = _await(items, cursor, end)
    if (
        items[cursor].opname != "WITH_CLEANUP_FINISH"
        or items[cursor + 1].opname != terminal
        or (terminal == "POP_FINALLY" and items[cursor + 1].arg != 0)
    ):
        raise ValueError("Historical exit completion differs")
    return cursor + 2


def render_block_with(items, start, end, render):
    """Return alias, body, async kind, shared continuation and next instruction."""
    offsets = {item.offset: index for index, item in enumerate(items)}
    try:
        version = sys.version_info[:2]
        if version not in {(3, 8), (3, 9), (3, 10)}:
            raise ValueError("Block context version differs")
        asynchronous = items[start].opname == "BEFORE_ASYNC_WITH"
        setup = _await(items, start + 1, end) if asynchronous else start
        if items[setup].opname != (
            "SETUP_ASYNC_WITH" if asynchronous else "SETUP_WITH"
        ):
            raise ValueError("Block context entry differs")
        handler = offsets[items[setup].jump_target]
        if not setup < handler < end:
            raise ValueError("Block context handler escapes its region")
        depth, pop = 1, None
        for index in range(setup + 1, handler):
            if items[index].opname in SETUPS:
                depth += 1
            elif items[index].opname == "POP_BLOCK":
                depth -= 1
                if depth == 0:
                    pop = index
                    break
        if pop is None:
            raise ValueError("Block context has no proven normal exit")
        if items[setup + 1].opname == "POP_TOP":
            view, body, alias = items, setup + 2, ""
        else:
            view, body, alias = loop_binding(items, setup + 1, pop)
        cursor = pop + 1
        returning = items[cursor].opname == "ROT_TWO"
        if returning:
            cursor += 1
        continuation = ()
        body_stop = pop
        if version == (3, 8):
            if items[cursor].opname != "BEGIN_FINALLY":
                raise ValueError("Historical context exit reason differs")
            cursor += 1
            if returning:
                cursor = _cleanup_38(
                    items, cursor, handler, asynchronous, "POP_FINALLY"
                )
                while items[cursor].opname in PADDING:
                    cursor += 1
                if items[cursor].opname != "RETURN_VALUE":
                    returned = iterator_return_cleanup(items, cursor, handler)
                    if returned is None:
                        raise ValueError("Historical held return differs")
                    cursor = returned
                if cursor + 1 != handler:
                    from pydecall.backends.legacy_context_exits import (
                        project_parent_block_exits,
                    )

                    copies = [pop] + [
                        i
                        for i in range(cursor + 1, handler)
                        if items[i].opname == "POP_BLOCK"
                    ]
                    from pydecall.backends.legacy_block_owners import block_pop_owners

                    owners = block_pop_owners(items)
                    copies = [i for i in copies if owners.get(i) == {setup}]
                    view = project_parent_block_exits(
                        items,
                        view,
                        copies,
                        handler,
                        0,
                        setup,
                        version,
                        asynchronous,
                        _await,
                        _cleanup_38,
                    )
                    body_stop = handler
            elif cursor != handler:
                raise ValueError("Historical fallthrough cleanup owner differs")
            join = _cleanup_38(items, handler, end, asynchronous, "END_FINALLY")
        else:
            normal = items[cursor : cursor + 4]
            if (
                len(normal) != 4
                or normal[0].opname != "LOAD_CONST"
                or normal[0].argval is not None
                or [(item.opname, item.arg) for item in normal[1:]]
                != [("COPY", 1), ("COPY", 1), ("CALL_FUNCTION", 3)]
            ):
                raise ValueError("Block normal exit invocation differs")
            cursor += 4
            if asynchronous:
                cursor = _await(items, cursor, handler)
            if items[cursor].opname != "POP_TOP":
                raise ValueError("Block normal exit result is not discarded")
            outside = cursor + 1
            if items[handler].opname != "WITH_EXCEPT_START":
                raise ValueError("Block exceptional exit invocation differs")
            branch = handler + 1
            if asynchronous:
                branch = _await(items, branch, end)
            if items[branch].opname != "POP_JUMP_IF_TRUE":
                raise ValueError("Block suppression branch differs")
            suppress = offsets[items[branch].jump_target]
            if (
                suppress != branch + 2
                or items[branch + 1].opname != "RERAISE"
                or items[branch + 1].arg != (1 if version == (3, 10) else None)
                or [i.opname for i in items[suppress : suppress + 5]]
                != ["POP_TOP", "POP_TOP", "POP_TOP", "POP_EXCEPT", "POP_TOP"]
            ):
                raise ValueError("Block suppression or reraise cleanup differs")
            join = suppress + 5
            normal_tail = [i for i in items[outside:handler] if i.opname not in PADDING]
            copies = [pop] + [
                i for i in range(outside, handler) if items[i].opname == "POP_BLOCK"
            ]
            if len(copies) > 1 and returning:
                from pydecall.backends.legacy_block_owners import block_pop_owners
                from pydecall.backends.legacy_context_exits import (
                    project_parent_block_exits,
                )

                owners = block_pop_owners(items)
                copies = [i for i in copies if owners.get(i) == {setup}]
                view = project_parent_block_exits(
                    items,
                    view,
                    copies,
                    handler,
                    join,
                    setup,
                    version,
                    asynchronous,
                    _await,
                    _cleanup_38,
                )
                body_stop = handler
            elif len(copies) > 1:
                if version != (3, 10):
                    raise ValueError("Distributed held-return cleanup is not modeled")
                invocation = items[pop + 1 : outside]
                shared = None
                for position, cleanup in enumerate(copies):
                    finish = (
                        copies[position + 1] if position + 1 < len(copies) else handler
                    )
                    copied = items[cleanup + 1 : cleanup + 1 + len(invocation)]
                    tail = items[cleanup + 1 + len(invocation) : finish]
                    if (
                        [signature(i) for i in copied]
                        != [signature(i) for i in invocation]
                        or not tail
                        or tail[-1].opname not in {"RETURN_VALUE", "RETURN_CONST"}
                        or any(i.jump_target is not None for i in tail)
                        or (
                            shared is not None
                            and [signature(i) for i in tail] != shared
                        )
                    ):
                        raise ValueError(
                            "Distributed block cleanup or continuation differs"
                        )
                    shared = [signature(i) for i in tail]
                targets = {items[i].offset for i in copies}
                view = tuple(
                    replace(item, jump_target=items[pop].offset)
                    if item.jump_target in targets
                    else item
                    for item in view
                )
                if [signature(i) for i in items[join : join + len(shared)]] != shared:
                    raise ValueError("Distributed block continuation is not shared")
            elif returning:
                returned = iterator_return_cleanup(items, outside, handler)
                if (
                    len(normal_tail) != 1 or normal_tail[0].opname != "RETURN_VALUE"
                ) and not (
                    returned is not None
                    and all(i.opname in PADDING for i in items[returned + 1 : handler])
                ):
                    raise ValueError("Block held-return continuation differs")
            elif len(normal_tail) == 1 and normal_tail[0].opname in JUMPS:
                target = offsets[normal_tail[0].jump_target]
                if target < join:
                    if not (
                        items[join].opname in JUMPS
                        and items[join].jump_target == normal_tail[0].jump_target
                        and items[join].stack_fallthrough
                        == normal_tail[0].stack_fallthrough
                        == 0
                    ):
                        raise ValueError("Block loop continuations differ")
                else:
                    if any(i.opname not in PADDING for i in items[join:target]):
                        raise ValueError("Block exit continuations do not join")
                    join = target
            else:
                fallback = [i for i in items[join:end] if i.opname not in PADDING]
                if (
                    not normal_tail
                    or normal_tail[-1].opname not in {"RETURN_VALUE", "RETURN_CONST"}
                    or any(i.jump_target is not None for i in normal_tail)
                    or [signature(i) for i in normal_tail]
                    != [signature(i) for i in fallback]
                ):
                    raise ValueError("Block duplicated terminal continuation differs")
                continuation = tuple(render(items, outside, handler))
                join = end
        if not handler < join <= end:
            raise ValueError("Block context continuation escapes its region")
        source = tuple(render(view, body, body_stop, tail_return=returning))
        return alias, source, asynchronous, continuation, join
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Historical context block not implemented: {exc}"
        ) from exc
