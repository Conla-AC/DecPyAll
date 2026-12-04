"""Prove duplicated block-stack parent exits around a returning child context."""

from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, signature
from pydecall.backends.loop_regions import iterator_return_cleanup

PADDING = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}


def _continuation(items, offsets, index):
    seen = set()
    while index not in seen:
        seen.add(index)
        if items[index].opname in PADDING:
            index += 1
        elif items[index].opname in JUMPS:
            index = offsets[items[index].jump_target]
        else:
            return index
    raise ValueError("Context continuation has a nonproductive jump cycle")


def project_parent_block_exits(
    items,
    view,
    copies,
    handler,
    join,
    owner,
    version,
    asynchronous,
    await_end,
    cleanup38,
):
    if len(copies) < 2:
        raise ValueError("Parent block exit count differs")
    offsets = {item.offset: index for index, item in enumerate(items)}
    projected = list(view)
    for position, pop in enumerate(copies):
        cursor = pop + 1
        held = items[cursor].opname == "ROT_TWO"
        if held != (position == 0):
            raise ValueError("Parent exit value ownership differs")
        if held:
            cursor += 1
        if version == (3, 8):
            if items[cursor].opname != "BEGIN_FINALLY":
                raise ValueError("Parent exit reason differs")
            cursor += 1
            if held:
                cursor = cleanup38(items, cursor, handler, asynchronous, "POP_FINALLY")
            elif cursor != handler:
                raise ValueError("Parent shared finalizer target differs")
        else:
            normal = items[cursor : cursor + 4]
            if (
                len(normal) != 4
                or normal[0].opname != "LOAD_CONST"
                or normal[0].argval is not None
                or [(i.opname, i.arg) for i in normal[1:]]
                != [("COPY", 1), ("COPY", 1), ("CALL_FUNCTION", 3)]
            ):
                raise ValueError("Parent block normal exit differs")
            cursor += 4
            if asynchronous:
                cursor = await_end(items, cursor, handler)
            if items[cursor].opname != "POP_TOP":
                raise ValueError("Parent block result is not discarded")
            cursor += 1
        if held:
            while items[cursor].opname in PADDING:
                cursor += 1
            if items[cursor].opname != "RETURN_VALUE":
                returned = iterator_return_cleanup(items, cursor, handler)
                if returned is None:
                    raise ValueError("Parent held value has no return")
                cursor = returned
            finish = cursor
        elif version == (3, 8):
            finish = cursor
        else:
            finish = cursor
            while finish < handler and items[finish].opname not in JUMPS | {
                "RETURN_VALUE",
                "RETURN_CONST",
            }:
                finish += 1
            if finish >= handler:
                raise ValueError("Parent fallback has no proven terminal")
            finish += 1
            tail = [i for i in items[cursor:finish] if i.opname not in PADDING]
            if not tail:
                raise ValueError("Parent fallback continuation is missing")
            if not (
                len(tail) == 1
                and tail[0].opname in JUMPS
                and (
                    _continuation(items, offsets, offsets[tail[0].jump_target])
                    == _continuation(items, offsets, join)
                )
            ) and [signature(i) for i in tail] != [
                signature(i) for i in items[join : join + len(tail)]
            ]:
                raise ValueError("Parent fallback continuation differs")
        for index in range(pop, finish):
            projected[index] = replace(
                projected[index], opname="NOP", arg=None, argval=None, jump_target=None
            )
    projected[owner] = replace(
        projected[owner], opname="NOP", arg=None, argval=None, jump_target=None
    )
    return tuple(projected)
