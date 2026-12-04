"""Recognize one synchronous generator-expression loop and its suspension frame."""

import inspect
import sys

from pydecall.backends.generator_regions import prepare_generator
from pydecall.backends.loop_bindings import loop_binding
from pydecall.backends.loop_regions import normal_for_exit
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
        if len(heads) != 1:
            raise ValueError("Nested generator loops not modeled")
        head = heads[0]
        if not eager:
            argument = head - 2 if items[head - 1].opname == "GET_ITER" else head - 1
            if (
                items[argument].opname not in {"LOAD_FAST", "LOAD_FAST_BORROW"}
                or items[argument].argval != ".0"
            ):
                raise ValueError("Generator iterator argument differs")
        stop = offsets[items[head].jump_target]
        view, body, target = loop_binding(items, head + 1, stop)
        yields = [i for i in range(body, stop) if items[i].opname == "YIELD_VALUE"]
        if len(yields) != 1:
            raise ValueError("Generator yield count differs")
        yield_index = yields[0]
        if (
            items[yield_index + 1].opname != "RESUME"
            or items[yield_index + 2].opname != "POP_TOP"
            or items[yield_index + 3].opname
            not in {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
            or items[yield_index + 3].jump_target != items[head].offset
            or yield_index + 4 != stop
        ):
            raise ValueError("Generator suspension continuation differs")
        branches = [
            i
            for i in range(body, yield_index)
            if items[i].opname.startswith("POP_JUMP")
        ]
        condition = ""
        element = body

        def expression(begin, finish):
            return render(
                view,
                offsets,
                begin,
                finish,
                module=False,
                private_class=private_class,
                expression_only=True,
            )[0]

        if branches:
            if len(branches) != 1:
                raise ValueError("Multiple generator filters not modeled")
            branch = branches[0]
            condition = expression(body, branch)
            destination = offsets[items[branch].jump_target]
            if (
                items[branch].opname == "POP_JUMP_IF_FALSE"
                and destination == yield_index + 3
            ):
                element = branch + 1
            elif (
                items[branch].opname == "POP_JUMP_IF_TRUE"
                and branch < destination < yield_index
            ):
                element = destination
                skipped = [
                    i for i in items[branch + 1 : element] if i.opname != "NOT_TAKEN"
                ]
                if (
                    len(skipped) != 1
                    or skipped[0].opname != "JUMP_BACKWARD"
                    or skipped[0].jump_target != items[head].offset
                ):
                    raise ValueError("Generator filter continuation differs")
            else:
                raise ValueError("Generator filter branch not modeled")
        after = normal_for_exit(items, stop, len(items))
        tail = [
            i
            for i in items[after:]
            if i.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        ]
        if not (
            (
                len(tail) == 1
                and tail[0].opname == "RETURN_CONST"
                and tail[0].argval is None
            )
            or (
                len(tail) == 2
                and tail[0].opname in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
                and tail[0].argval is None
                and tail[1].opname == "RETURN_VALUE"
            )
        ):
            raise ValueError("Generator terminal return differs")
        suffix = " if " + condition if condition else ""
        return (
            "("
            + expression(element, yield_index)
            + " for "
            + target
            + " in "
            + str(iterable)
            + suffix
            + ")"
        )
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Generator expression region not modeled: {exc}"
        ) from exc
