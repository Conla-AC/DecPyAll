"""Recover ordered synchronous comprehension clauses without moving calls."""

import ast
import sys
from dataclasses import replace

from pydecall.backends.loop_bindings import loop_binding
from pydecall.backends.loop_regions import normal_for_exit

PADDING = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
BACK = {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}


def comprehension_source(kind, clauses, element, iterable):
    parts = []
    for target, inner, filters in clauses:
        parts.append(f" for {target} in {iterable if inner is None else inner}")
        for condition, multiline in filters:
            parts.append(("\n" if multiline else " ") + "if " + condition)
    opening, closing = ("[", "]") if kind == "list" else ("{", "}")
    return opening + element + "".join(parts) + closing


def render_inline_clauses(items, offsets, heads, append, render):
    loops = []
    view = items
    for head in heads:
        stop = offsets[items[head].jump_target]
        if not head < stop < len(items) or (
            loops and not loops[-1][0] < head < stop < loops[-1][1]
        ):
            raise ValueError("Comprehension loops are not strictly nested")
        view, body, target = loop_binding(view, head + 1, stop)
        loops.append((head, stop, body, target))
    last_head, last_stop, last_body, _ = loops[-1]
    if not last_body <= append < last_stop:
        raise ValueError("Comprehension result is outside the innermost loop")
    cursor = append + 1
    while cursor < last_stop and items[cursor].opname in PADDING:
        cursor += 1
    if (
        items[cursor].opname not in BACK
        or items[cursor].jump_target != items[last_head].offset
        or any(i.opname not in PADDING for i in items[cursor + 1 : last_stop])
    ):
        raise ValueError("Comprehension append back edge differs")
    latches = [None] * (len(loops) - 1) + [cursor]
    for level in reversed(range(len(loops) - 1)):
        head, stop, _, _ = loops[level]
        cursor = normal_for_exit(items, loops[level + 1][1], len(items))
        while cursor < stop and items[cursor].opname in PADDING:
            cursor += 1
        if (
            cursor >= stop
            or items[cursor].opname not in BACK
            or items[cursor].jump_target != items[head].offset
            or any(i.opname not in PADDING for i in items[cursor + 1 : stop])
        ):
            raise ValueError("Nested comprehension does not resume its parent")
        latches[level] = cursor
    clauses = []
    iterable = None
    element_begin = None
    for level, (head, _stop, body, target) in enumerate(loops):
        finish = append if level + 1 == len(loops) else loops[level + 1][0] - 1
        if level + 1 < len(loops) and items[finish].opname != "GET_ITER":
            raise ValueError("Nested comprehension iterable conversion differs")
        if level + 1 < len(loops):
            conversions = 1
            while finish > body and items[finish - 1].opname == "GET_ITER":
                finish -= 1
                conversions += 1
            if conversions > 2 or conversions == 2 and sys.version_info[:2] != (3, 13):
                raise ValueError("Nested iterator conversion count differs")
        filters = []
        begin = body
        branches = [
            i for i in range(body, finish) if items[i].opname.startswith("POP_JUMP")
        ]
        consumed = set()
        for branch in branches:
            if branch in consumed:
                continue
            if branch < begin:
                raise ValueError("Filter branch crosses an earlier condition")
            value = render(view, begin, branch, expression=True)[0]
            op = items[branch].opname
            destination = offsets[items[branch].jump_target]
            skipped = (
                [i for i in items[branch + 1 : destination] if i.opname not in PADDING]
                if branch < destination < finish
                else []
            )
            if skipped and not (
                len(skipped) == 1
                and skipped[0].opname in BACK
                and skipped[0].jump_target == items[head].offset
            ):
                from pydecall.backends.boolean_regions import reduce_boolean_condition

                def expression(view, _offsets, first, last, *, module, expression_only):
                    return render(view, first, last, expression=expression_only)

                taking_condition = {
                    "POP_JUMP_IF_TRUE": str(value),
                    "POP_JUMP_IF_FALSE": f"not ({value})",
                    "POP_JUMP_IF_NONE": f"({value}) is None",
                    "POP_JUMP_IF_NOT_NONE": f"({value}) is not None",
                }[op]
                first = replace(items[branch], opname="POP_JUMP_IF_TRUE")
                value, terminal, _, destination = reduce_boolean_condition(
                    view,
                    offsets,
                    branch + 1,
                    finish,
                    first,
                    taking_condition,
                    expression,
                    module=False,
                )
                last_branch = offsets[terminal.offset]
                if last_branch == branch:
                    raise ValueError("Compound filter graph cannot be reduced")
                consumed.update(i for i in branches if branch < i <= last_branch)
                branch = last_branch
                op = terminal.opname
            taking = {
                "POP_JUMP_IF_TRUE": str(value),
                "POP_JUMP_IF_FALSE": f"not ({value})",
                "POP_JUMP_IF_NONE": f"({value}) is None",
                "POP_JUMP_IF_NOT_NONE": f"({value}) is not None",
            }.get(op)
            if taking is None:
                raise ValueError("Comprehension filter polarity differs")
            if destination in {head, latches[level]}:
                condition = (
                    str(value) if op == "POP_JUMP_IF_FALSE" else f"not ({taking})"
                )
                filters.append((condition, destination == latches[level]))
                begin = branch + 1
            elif branch < destination < finish:
                skipped = [
                    i
                    for i in items[branch + 1 : destination]
                    if i.opname not in PADDING
                ]
                if (
                    len(skipped) != 1
                    or skipped[0].opname not in BACK
                    or skipped[0].jump_target != items[head].offset
                ):
                    raise ValueError("Filter failure does not resume its own clause")
                filters.append((taking, False))
                begin = destination
            else:
                raise ValueError("Comprehension filter escapes its own clause")
        # A separate target store and following local load on different source
        # lines must not become STORE_FAST_LOAD_FAST when rendered on one line.
        binding = head + 1
        if (
            sys.version_info[:2] >= (3, 13)
            and items[binding].opname == "STORE_FAST"
            and items[binding + 1].opname
            in {"LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_FAST_CHECK"}
            and items[binding].source_line is not None
            and items[binding + 1].source_line is not None
            and items[binding].source_line != items[binding + 1].source_line
        ):
            target = "\n" + target + "\n"
        clauses.append((target, iterable, tuple(filters)))
        if level + 1 < len(loops):
            iterable = render(view, begin, finish, expression=True)[0]
        else:
            element_begin = begin
    if items[append].opname == "MAP_ADD":
        pair_view = list(view)
        pair_view[append] = replace(
            items[append], opname="BUILD_TUPLE", arg=2, argval=2
        )
        pair = render(tuple(pair_view), element_begin, append + 1, expression=True)[0]
        node = ast.parse(pair, mode="eval").body
        if not isinstance(node, ast.Tuple) or len(node.elts) != 2:
            raise ValueError("Mapping comprehension key/value pair differs")
        element = ": ".join(ast.get_source_segment(pair, item) for item in node.elts)
    else:
        element = render(view, element_begin, append, expression=True)[0]
    return tuple(clauses), element
