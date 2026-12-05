"""Validate a synchronous generator-expression frame and its ordered clauses."""

import dis
import inspect
import sys

from pydecall.backends.generator_regions import prepare_generator
from pydecall.core.errors import DecompilationError
from pydecall.frontend.instructions import decode_native


def render_generator_expression(code, iterable, render, *, private_class=None):
    if (
        code.co_name != "<genexpr>"
        or code.co_argcount != 1
        or code.co_varnames[0] != ".0"
        or not code.co_flags & inspect.CO_GENERATOR
        or code.co_flags & (inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR)
    ):
        raise DecompilationError("Generator expression identity/flags differ")
    decoded = decode_native(code)
    eager = sys.version_info[:2] >= (3, 15)
    items = prepare_generator(
        decoded.instructions,
        decoded.exception_entries,
        eager_genexpr=eager,
        filter_graph=True,
    )
    offsets = {item.offset: i for i, item in enumerate(items)}
    try:
        heads = [i for i, item in enumerate(items) if item.opname == "FOR_ITER"]
        if not heads:
            raise ValueError("Generator loop is missing")
        head = heads[0]
        if not eager:
            argument = head - 2 if items[head - 1].opname == "GET_ITER" else head - 1
            if (
                items[argument].opname not in {"LOAD_FAST", "LOAD_FAST_BORROW"}
                or items[argument].argval != ".0"
            ):
                raise ValueError("Generator iterator argument differs")
        from pydecall.backends.generator_clauses import render_generator_clauses

        return render_generator_clauses(
            items,
            offsets,
            heads,
            iterable,
            render,
            private_class,
            source_lines={
                i.offset: getattr(i.positions, "lineno", None)
                for i in dis.get_instructions(code)
            }
            if sys.version_info[:2] >= (3, 11)
            else None,
        )
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Generator expression region not modeled: {exc}"
        ) from exc
