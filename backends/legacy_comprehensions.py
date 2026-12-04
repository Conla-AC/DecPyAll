"""Validate the separate comprehension-function protocol used before PEP 709."""

import inspect
import sys

from pydecall.backends.comprehension_clauses import (
    comprehension_source,
    render_inline_clauses,
)
from pydecall.core.errors import DecompilationError
from pydecall.frontend.instructions import decode_native


def render_legacy_comprehension(code, iterable, render, *, private_class=None):
    kinds = {
        "<listcomp>": ("list", "BUILD_LIST", "LIST_APPEND"),
        "<setcomp>": ("set", "BUILD_SET", "SET_ADD"),
        "<dictcomp>": ("dict", "BUILD_MAP", "MAP_ADD"),
    }
    try:
        if (
            sys.version_info[:2] >= (3, 12)
            or code.co_name not in kinds
            or code.co_argcount != 1
            or code.co_kwonlyargcount
            or code.co_varnames[0] != ".0"
            or code.co_flags
            & (inspect.CO_GENERATOR | inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR)
        ):
            raise ValueError("Historical comprehension identity differs")
        kind, builder, append_op = kinds[code.co_name]
        decoded = decode_native(code)
        items = decoded.instructions
        if decoded.exception_entries:
            raise ValueError("Historical comprehension has unmodeled protection")
        offsets = {item.offset: index for index, item in enumerate(items)}
        cursor = 0
        if items[cursor].opname == "COPY_FREE_VARS":
            cursor += 1
        if sys.version_info[:2] == (3, 11):
            if (items[cursor].opname, items[cursor].arg) != ("RESUME", 0):
                raise ValueError("Historical comprehension entry differs")
            cursor += 1
        if (
            (items[cursor].opname, items[cursor].arg) != (builder, 0)
            or items[cursor + 1].opname != "LOAD_FAST"
            or items[cursor + 1].argval != ".0"
            or items[cursor + 2].opname != "FOR_ITER"
        ):
            raise ValueError("Historical comprehension iterator setup differs")
        head = cursor + 2
        stop = offsets[items[head].jump_target]
        if stop + 1 != len(items) or items[stop].opname != "RETURN_VALUE":
            raise ValueError("Historical comprehension result return differs")
        heads = [i for i in range(head, stop) if items[i].opname == "FOR_ITER"]
        appends = [i for i in range(head, stop) if items[i].opname == append_op]
        if len(appends) != 1 or items[appends[0]].arg != len(heads) + 1:
            raise ValueError("Historical comprehension insertion differs")

        def region(view, begin, finish, *, expression=False):
            return render(
                view,
                offsets,
                begin,
                finish,
                module=False,
                private_class=private_class,
                expression_only=expression,
            )

        clauses, element = render_inline_clauses(
            items, offsets, heads, appends[0], region
        )
        return comprehension_source(kind, clauses, element, iterable)
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Historical comprehension not implemented: {exc}"
        ) from exc
