"""Recover ordered synchronous generator clauses from nested iterator regions."""

import sys

from pydecall.backends.loop_bindings import loop_binding
from pydecall.backends.loop_regions import normal_for_exit

_PADDING = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
_BACK = {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}


def render_generator_clauses(
    items, offsets, heads, iterable, render, private_class, *, source_lines=None
):
    loops = []
    view = items
    for head in heads:
        stop = offsets[items[head].jump_target]
        if not head < stop < len(items) or (
            loops and not loops[-1][0] < head < stop < loops[-1][1]
        ):
            raise ValueError("Generator loops are not strictly nested")
        view, body, target = loop_binding(view, head + 1, stop)
        loops.append((head, stop, body, target))
    last_head, last_stop, last_body, _ = loops[-1]
    yields = [
        index
        for index in range(last_body, last_stop)
        if items[index].opname == "YIELD_VALUE"
    ]
    if len(yields) != 1:
        raise ValueError("Generator yield count differs")
    yielding = yields[0]
    cursor = yielding + 1
    if sys.version_info[:2] >= (3, 11):
        if items[cursor].opname != "RESUME":
            raise ValueError("Generator suspension resume differs")
        cursor += 1
    if items[cursor].opname != "POP_TOP":
        raise ValueError("Generator suspension value is not discarded")
    cursor += 1
    while cursor < last_stop and items[cursor].opname == "EXTENDED_ARG":
        cursor += 1
    if (
        items[cursor].opname not in _BACK
        or items[cursor].jump_target != items[last_head].offset
        or any(item.opname not in _PADDING for item in items[cursor + 1 : last_stop])
    ):
        raise ValueError("Generator suspension back edge differs")
    latches = [None] * (len(loops) - 1) + [cursor]
    for level in reversed(range(len(loops) - 1)):
        head, stop, _, _ = loops[level]
        child_stop = loops[level + 1][1]
        cursor = normal_for_exit(items, child_stop, len(items))
        while cursor < stop and items[cursor].opname in _PADDING:
            cursor += 1
        if (
            cursor >= stop
            or items[cursor].opname not in _BACK
            or items[cursor].jump_target != items[head].offset
            or any(item.opname not in _PADDING for item in items[cursor + 1 : stop])
        ):
            raise ValueError("Nested generator exhaustion does not resume its parent")
        latches[level] = cursor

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

    clauses = []
    for level, (head, _stop, body, target) in enumerate(loops):
        finish = yielding if level + 1 == len(loops) else loops[level + 1][0] - 1
        if level + 1 < len(loops) and items[finish].opname != "GET_ITER":
            raise ValueError("Nested generator iterable is not converted once")
        if level + 1 < len(loops):
            conversions = 1
            while finish > body and items[finish - 1].opname == "GET_ITER":
                finish -= 1
                conversions += 1
            if conversions > 2 or conversions == 2 and sys.version_info[:2] != (3, 13):
                raise ValueError("Unrecognized nested iterator conversion count")
        branches = [
            index
            for index in range(body, finish)
            if items[index].opname.startswith("POP_JUMP")
        ]
        # A COPY-preserving branch belongs to the yielded operand, rather
        # than a filter that consumes its predicate and resumes the loop.
        from pydecall.backends.expression_regions import short_circuit_region

        operand_branches = set()
        for branch in branches:
            copy = branch - 1
            if items[copy].opname == "TO_BOOL":
                copy -= 1
            if copy >= body and (items[copy].opname, items[copy].arg) == ("COPY", 1):
                short_circuit_region(items, offsets, copy, finish)
                operand_branches.add(branch)
        branches = [branch for branch in branches if branch not in operand_branches]
        element, condition = body, ""
        multiline = False
        if branches:
            if source_lines is not None:
                header_line = source_lines.get(items[head].offset)
                filter_line = source_lines.get(items[body].offset)
                multiline = (
                    header_line is not None
                    and filter_line is not None
                    and filter_line > header_line
                )
            branch = branches[0]
            value = expression(body, branch)
            terminal = items[branch]
            if len(branches) > 1:
                from pydecall.backends.boolean_regions import reduce_boolean_condition

                value, terminal, _, _ = reduce_boolean_condition(
                    view,
                    offsets,
                    branch + 1,
                    finish,
                    terminal,
                    value,
                    render,
                    module=False,
                )
                branch = offsets[terminal.offset]
                if branch != branches[-1]:
                    raise ValueError("Unconsumed generator filter branches")
            op = terminal.opname
            destination = offsets[terminal.jump_target]
            if source_lines is None:
                multiline = destination == latches[level]
            jumping = {
                "POP_JUMP_IF_TRUE": str(value),
                "POP_JUMP_IF_FALSE": f"not ({value})",
                "POP_JUMP_IF_NONE": f"({value}) is None",
                "POP_JUMP_IF_NOT_NONE": f"({value}) is not None",
            }.get(op)
            if jumping is None:
                raise ValueError("Generator filter polarity differs")
            if destination in {head, latches[level]}:
                condition = (
                    str(value) if op == "POP_JUMP_IF_FALSE" else f"not ({jumping})"
                )
                element = branch + 1
            elif branch < destination < finish:
                skipped = [
                    item
                    for item in items[branch + 1 : destination]
                    if item.opname not in _PADDING
                ]
                if (
                    len(skipped) != 1
                    or skipped[0].opname not in _BACK
                    or skipped[0].jump_target != items[head].offset
                ):
                    raise ValueError("Generator filter does not resume its own loop")
                condition, element = jumping, destination
            else:
                raise ValueError("Generator filter escapes its own clause")
        separator = " "
        if level and source_lines is not None:
            prior_line = source_lines.get(items[loops[level - 1][0] + 1].offset)
            binding_line = source_lines.get(items[head + 1].offset)
            if (
                prior_line is not None
                and binding_line is not None
                and binding_line > prior_line
            ):
                separator = "\n"
        clauses.append(
            separator
            + "for "
            + target
            + " in "
            + str(iterable)
            + (("\nif " if multiline else " if ") + condition if condition else "")
        )
        iterable = expression(element, finish)
    after = normal_for_exit(items, loops[0][1], len(items))
    tail = [item for item in items[after:] if item.opname not in _PADDING]
    if not (
        len(tail) == 1
        and tail[0].opname == "RETURN_CONST"
        and tail[0].argval is None
        or len(tail) == 2
        and tail[0].opname in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
        and tail[0].argval is None
        and tail[1].opname == "RETURN_VALUE"
    ):
        raise ValueError("Generator terminal return differs")
    return "(" + str(iterable) + "".join(clauses) + ")"
