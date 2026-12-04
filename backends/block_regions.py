"""Recognize pre-exception-table try blocks with explicit stack cleanup."""

from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, block, signature
from pydecall.core.errors import DecompilationError


def render_setup(items, start, end, render):
    offsets = {item.offset: i for i, item in enumerate(items)}
    try:
        handler = offsets[items[start].jump_target]
        if not start < handler < end:
            raise ValueError("Handler escapes its enclosing region")
        depth, pop = 1, None
        for i in range(start + 1, handler):
            if items[i].opname in {"SETUP_FINALLY", "SETUP_EXCEPT"}:
                depth += 1
            elif items[i].opname == "POP_BLOCK":
                depth -= 1
                if depth == 0:
                    pop = i
                    break
        if pop is None:
            raise ValueError("Normal block cleanup is missing")
        if items[handler].opname == "COPY" and items[handler].arg == 1:
            return _except(items, offsets, start, pop, handler, end, render)
        return _finally(items, offsets, start, pop, handler, end, render)
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Historical exception block not implemented: {exc}"
        ) from exc


def _except(items, offsets, start, pop, handler, end, render):
    cursor, handlers, joins = handler, [], []
    view = list(items)
    view[pop] = replace(view[pop], opname="NOP")
    while cursor < end and items[cursor].opname == "COPY" and items[cursor].arg == 1:
        match = next(
            (
                i
                for i in range(cursor + 1, end)
                if items[i].opname == "JUMP_IF_NOT_EXC_MATCH"
                or (
                    items[i].opname == "COMPARE_OP"
                    and items[i].argrepr == "exception match"
                )
            ),
            None,
        )
        if match is None:
            raise ValueError("Exception matcher is missing")
        branch = match if items[match].opname == "JUMP_IF_NOT_EXC_MATCH" else match + 1
        following = offsets[items[branch].jump_target]
        if not branch < following < end:
            raise ValueError("Exception match exit escapes its region")
        if [i.opname for i in items[branch + 1 : branch + 4]] != ["POP_TOP"] * 3:
            raise ValueError("Exception binding cleanup is not canonical")
        body = branch + 4
        pops = [i for i in range(body, following) if items[i].opname == "POP_EXCEPT"]
        if len(pops) != 1:
            raise ValueError("Exception cleanup is not linear")
        cleanup = pops[0]
        view[cleanup] = replace(view[cleanup], opname="NOP")
        tail = following - 1
        if items[tail].opname in JUMPS:
            joins.append(offsets[items[tail].jump_target])
            finish = tail
        elif items[tail].opname == "RETURN_VALUE":
            finish = following
        else:
            raise ValueError("Exception handler has no proven exit")
        kind = render(items, cursor + 1, match, expression=True)[0]
        handlers.append(("except " + kind + ":", body, finish))
        cursor = following
    if items[cursor].opname not in {"RERAISE", "END_FINALLY"}:
        raise ValueError("Unmatched exception is not reraised")
    normal = items[pop + 1 : handler]
    if normal and normal[-1].opname in JUMPS:
        join = offsets[normal[-1].jump_target]
        joins.append(join)
        tried = render(items, start + 1, pop)
        otherwise = render(items, pop + 1, handler - 1)
    elif normal and normal[-1].opname == "RETURN_VALUE":
        tried = render(tuple(view), start + 1, handler)
        otherwise = []
        join = cursor + 1
    else:
        raise ValueError("Normal exception path has no proven exit")
    if any(target != join for target in joins) or not cursor < join <= end:
        raise ValueError("Exception continuations do not join")
    result = ["try:\n" + block(tried)]
    for heading, begin, finish in handlers:
        result.append(heading + "\n" + block(render(tuple(view), begin, finish)))
    if otherwise:
        result.append("else:\n" + block(otherwise))
    return result, join


def _finally(items, offsets, start, pop, handler, end, render):
    unwind = next(
        (
            i
            for i in range(handler, end)
            if items[i].opname in {"RERAISE", "END_FINALLY"}
        ),
        None,
    )
    if unwind is None:
        raise ValueError("Finalizer has no unwind exit")
    finalizer = items[handler:unwind]
    if any(i.jump_target is not None for i in finalizer):
        raise ValueError("Branching historical finalizer is not modeled")
    view = list(items)
    view[pop] = replace(view[pop], opname="NOP")
    boundary = pop + 1
    if items[boundary].opname == "CALL_FINALLY":
        if items[boundary].jump_target != items[handler].offset:
            raise ValueError("Finalizer call target differs")
        view[boundary] = replace(view[boundary], opname="NOP")
        boundary += 1
    else:
        normal = items[boundary : boundary + len(finalizer)]
        if [signature(i) for i in normal] != [signature(i) for i in finalizer]:
            raise ValueError("Normal and unwind finalizers differ")
        for i in range(boundary, boundary + len(finalizer)):
            view[i] = replace(view[i], opname="NOP")
        boundary += len(finalizer)
    continuation = items[boundary:handler]
    if len(continuation) == 1 and continuation[0].opname == "RETURN_VALUE":
        tried = render(tuple(view), start + 1, handler)
        join = unwind + 1
    elif len(continuation) == 1 and continuation[0].opname in JUMPS:
        tried = render(items, start + 1, pop)
        join = offsets[continuation[0].jump_target]
    else:
        # 3.10 duplicates the finalizer and the following return at each exit
        # from an inner handler chain. Prove every copy before sharing source.
        cleanups = [pop] + [
            i for i in range(pop + 1, handler) if items[i].opname == "POP_BLOCK"
        ]
        if len(cleanups) < 2:
            raise ValueError("Finalizer continuation is not a proven return or join")
        tails = []
        for pos, cleanup in enumerate(cleanups):
            finish = cleanups[pos + 1] if pos + 1 < len(cleanups) else handler
            copied = items[cleanup + 1 : cleanup + 1 + len(finalizer)]
            tail = items[cleanup + 1 + len(finalizer) : finish]
            if (
                [signature(i) for i in copied] != [signature(i) for i in finalizer]
                or len(tail) < 2
                or tail[-1].opname != "RETURN_VALUE"
                or any(i.jump_target is not None for i in tail)
            ):
                raise ValueError("Distributed finalizer copy or continuation differs")
            tails.append(tail)
        if any(
            [signature(i) for i in tail] != [signature(i) for i in tails[0]]
            for tail in tails
        ):
            raise ValueError("Distributed finalizer returns differ")
        targets = {items[i].offset for i in cleanups}
        projected = tuple(
            replace(i, jump_target=items[pop].offset) if i.jump_target in targets else i
            for i in items
        )
        tried = render(projected, start + 1, pop)
        outside = render(items, pop + 1 + len(finalizer), cleanups[1])
        return [
            "try:\n" + block(tried),
            "finally:\n" + block(render(items, handler, unwind)),
        ] + outside, unwind + 1
    if not unwind < join <= end:
        raise ValueError("Finalizer continuation escapes its enclosing region")
    return [
        "try:\n" + block(tried),
        "finally:\n" + block(render(items, handler, unwind)),
    ], join
