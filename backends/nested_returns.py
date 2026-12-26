"""Prove two nested typed returns and both active-exception unwind levels."""

from dataclasses import replace

from pydecall.backends.exception_common import block
from pydecall.backends.exception_graph import _merged
from pydecall.core.errors import DecompilationError

_PADDING = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}


def render_nested_return_handlers(items, entries, render):
    # Two protected bodies require six separated unwind intervals in this shape.
    if len(entries) < 8:
        return None
    primary = sorted((e for e in entries if not e.lasti), key=lambda e: e.depth)
    if len(primary) != 2 or [e.depth for e in primary] != [0, 1]:
        return None
    offsets = {item.offset: i for i, item in enumerate(items)}
    outer, inner = primary
    try:
        start, stop, first = (
            offsets[v] for v in (outer.start, outer.end, outer.target)
        )
        begin, end, child = (offsets[v] for v in (inner.start, inner.end, inner.target))
        outer_cleanup = len(items) - 3
        outer_unmatched = outer_cleanup - 1
        inner_cleanup = outer_unmatched - 3
        inner_unmatched = inner_cleanup - 1
        if not start < stop < first < begin < end < child < inner_unmatched:
            return None
        for unmatched, cleanup in [
            (inner_unmatched, inner_cleanup),
            (outer_unmatched, outer_cleanup),
        ]:
            if [(i.opname, i.arg) for i in items[unmatched : cleanup + 3]] != [
                ("RERAISE", 0),
                ("COPY", 3),
                ("POP_EXCEPT", None),
                ("RERAISE", 1),
            ]:
                return None
        if [i.opname for i in items[stop:first] if i.opname not in _PADDING] != [
            "RETURN_VALUE"
        ]:
            return None
        normal = [i for i in range(end, child) if items[i].opname not in _PADDING]
        if [(items[i].opname, items[i].arg) for i in normal] != [
            ("SWAP", 2),
            ("POP_EXCEPT", None),
            ("RETURN_VALUE", None),
        ]:
            return None
        headers = []
        for handler, unmatched in [(first, outer_unmatched), (child, inner_unmatched)]:
            if items[handler].opname != "PUSH_EXC_INFO":
                return None
            checks = [
                i
                for i in range(handler + 1, unmatched)
                if items[i].opname == "CHECK_EXC_MATCH"
                and items[i + 1].jump_target == items[unmatched].offset
            ]
            if len(checks) != 1:
                return None
            check = checks[0]
            if items[check + 1].opname != "POP_JUMP_IF_FALSE":
                return None
            binding = check + 2
            if items[binding].opname == "NOT_TAKEN":
                binding += 1
            if items[binding].opname != "POP_TOP":
                return None
            headers.append((handler, check, binding + 1))
        outer_body, inner_body = headers[0][2], headers[1][2]
        if any(i.opname not in _PADDING for i in items[outer_body:begin]):
            return None
        if [(i.opname, i.arg) for i in items[inner_body : inner_body + 2]] != [
            ("POP_EXCEPT", None),
            ("POP_EXCEPT", None),
        ]:
            return None
        tail = [
            i
            for i in items[inner_body + 2 : inner_unmatched]
            if i.opname not in _PADDING
        ]
        if not (
            len(tail) == 1
            and tail[0].opname == "RETURN_CONST"
            or len(tail) == 2
            and tail[0].opname
            in {"LOAD_CONST", "LOAD_COMMON_CONSTANT", "LOAD_SMALL_INT"}
            and tail[1].opname == "RETURN_VALUE"
        ):
            return None
        expected = [
            (
                items[first].offset,
                items[outer_body].offset,
                items[outer_cleanup].offset,
                1,
                True,
            ),
            (
                items[normal[0]].offset,
                items[normal[1]].offset,
                items[outer_cleanup].offset,
                1,
                True,
            ),
            (
                items[child].offset,
                items[inner_body].offset,
                items[inner_cleanup].offset,
                2,
                True,
            ),
            (
                items[inner_body].offset,
                items[inner_body + 1].offset,
                items[outer_cleanup].offset,
                1,
                True,
            ),
            (
                items[inner_unmatched].offset,
                items[inner_cleanup].offset,
                items[inner_cleanup].offset,
                2,
                True,
            ),
            (
                items[inner_cleanup].offset,
                items[outer_cleanup].offset,
                items[outer_cleanup].offset,
                1,
                True,
            ),
        ]
        actual = [
            (e.start, e.end, e.target, e.depth, e.lasti) for e in entries if e.lasti
        ]
        if _merged(actual, items) != _merged(expected, items):
            return None
        view = list(items)
        for i in [normal[0], normal[1], inner_body, inner_body + 1]:
            view[i] = replace(
                view[i], opname="NOP", arg=None, argval=None, jump_target=None
            )
        outer_type = render(items, first + 1, headers[0][1], expression=True)[0]
        inner_type = render(items, child + 1, headers[1][1], expression=True)[0]
        nested = [
            "try:\n" + block(render(tuple(view), begin, child)),
            "except "
            + inner_type
            + ":\n"
            + block(render(tuple(view), inner_body, inner_unmatched)),
        ]
        return render(items, 0, start) + [
            "try:\n" + block(render(items, start, first)),
            "except " + outer_type + ":\n" + block(nested),
        ]
    except (IndexError, KeyError, ValueError, DecompilationError):
        return None
