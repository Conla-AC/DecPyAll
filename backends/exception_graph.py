"""Recover linear handler chains and exact exception-alias erasure graphs."""

from dataclasses import replace

from pydecall.backends.exception_common import JUMPS, block, signature
from pydecall.core.compat import dataclass, zip
from pydecall.core.errors import DecompilationError, UnbalancedStackError

_STORES = {"STORE_NAME", "STORE_FAST", "STORE_GLOBAL", "STORE_DEREF"}
_NONE_LOADS = {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}


@dataclass(frozen=True, slots=True)
class Handler:
    heading: str
    body: int
    render_start: int
    pop: int
    continuation: int
    end: int
    swapped: bool
    raising: bool = False
    terminal_returns: bool = False


def _edge(edges, instructions, start, end, target):
    if start < end:
        edges.append(
            (
                instructions[start].offset,
                instructions[end].offset,
                instructions[target].offset,
                1,
                True,
            )
        )


def _merged(edges, instructions=()):
    merged = []
    markers = {item.offset: item for item in instructions if item.opname == "NOT_TAKEN"}
    for edge in sorted(edges):
        contiguous = bool(merged and merged[-1][1] == edge[0])
        if merged and merged[-1][1] in markers:
            marker = markers[merged[-1][1]]
            # 3.14 may split a cleanup interval around this compiler marker.
            # Coalesce for recognition only; final verification uses raw table bytes.
            contiguous = contiguous or marker.offset + marker.size == edge[0]
        if merged and contiguous and merged[-1][2:] == edge[2:]:
            previous = merged.pop()
            merged.append((previous[0], edge[1], *previous[2:]))
        else:
            merged.append(edge)
    return merged


def _erase_matches(instructions, start, name, store):
    load, assign, delete = instructions[start : start + 3]
    return (
        load.opname in _NONE_LOADS
        and load.argval is None
        and assign.opname == store
        and assign.argval == name
        and delete.opname == store.replace("STORE_", "DELETE_")
        and delete.argval == name
    )


def _parse_handlers(
    instructions, offsets, first, cleanup, render, *, terminal_returns=False
):
    handlers, edges = [], []
    masked = list(instructions)
    header, cursor = first, first + 1
    while cursor < cleanup:
        if instructions[cursor].opname == "RERAISE":
            if instructions[cursor].arg != 0 or cursor + 1 != cleanup:
                raise ValueError("Unmatched exception exit is not canonical")
            _edge(edges, instructions, cursor, cleanup, cleanup)
            break
        if instructions[cursor].opname == "POP_TOP":
            heading, binding, following = "except:", cursor, cleanup
        else:
            checks = [
                i
                for i in range(cursor, cleanup)
                if instructions[i].opname == "CHECK_EXC_MATCH"
            ]
            if not checks:
                raise ValueError("Typed handler matcher not found")
            check = checks[0]
            branch = instructions[check + 1]
            if branch.opname != "POP_JUMP_IF_FALSE":
                raise ValueError("Typed handler branch not supported")
            following = offsets[branch.jump_target]
            if not check + 1 < following <= cleanup:
                raise ValueError("Handler branch does not move forward")
            expression = render(instructions, cursor, check, expression=True)[0]
            heading = "except " + expression
            binding = check + 2
            if instructions[binding].opname == "NOT_TAKEN":
                binding += 1
        alias = None
        store = instructions[binding].opname
        body = binding + 1
        render_start = body
        if store in _STORES or store == "STORE_FAST_LOAD_FAST":
            if store == "STORE_FAST_LOAD_FAST":
                alias, loaded = instructions[binding].argval
                store = "STORE_FAST"
                masked[binding] = replace(
                    instructions[binding], opname="LOAD_FAST", argval=loaded
                )
                render_start = binding
            else:
                alias = instructions[binding].argval
            if not isinstance(alias, str) or not alias.isidentifier():
                raise ValueError("Invalid exception alias")
            heading += " as " + alias
        elif store != "POP_TOP":
            raise ValueError("Exception binding not supported")
        if not heading.endswith(":"):
            heading += ":"
        pops = [
            i for i in range(body, following) if instructions[i].opname == "POP_EXCEPT"
        ]
        failure = following - 4
        raised_end = following if alias is None else failure
        terminal = next(
            (
                item
                for item in reversed(instructions[body:raised_end])
                if item.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
            ),
            None,
        )
        if not pops and terminal is not None and terminal.opname == "RAISE_VARARGS":
            if terminal.arg not in {0, 1, 2}:
                raise ValueError("Invalid terminal exception raise")
            if alias is None:
                _edge(edges, instructions, header, following, cleanup)
            else:
                if not _erase_matches(instructions, failure, alias, store) or (
                    instructions[following - 1].opname,
                    instructions[following - 1].arg,
                ) != ("RERAISE", 1):
                    raise ValueError("Raising handler does not erase its alias")
                _edge(edges, instructions, header, body, cleanup)
                _edge(edges, instructions, body, failure, failure)
                _edge(edges, instructions, failure, following, cleanup)
            handlers.append(
                Handler(
                    heading,
                    body,
                    render_start,
                    raised_end,
                    raised_end,
                    raised_end,
                    False,
                    True,
                )
            )
            if following == cleanup:
                break
            header = cursor = following
            continue
        if len(pops) != 1:
            # A terminal conditional suite can duplicate POP_EXCEPT and the
            # alias erasure for each implicit None return. Prove every leaf
            # and every protected interval; no arbitrary cleanup is removed.
            if not terminal_returns or not 2 <= len(pops) <= 16:
                raise ValueError("Nonlinear exception handler cleanup not supported")
            leaf_end = following if alias is None else failure
            if alias is not None:
                if not _erase_matches(instructions, failure, alias, store) or (
                    instructions[following - 1].opname,
                    instructions[following - 1].arg,
                ) != ("RERAISE", 1):
                    raise ValueError("Terminal handler alias failure exit differs")
                _edge(edges, instructions, header, body, cleanup)
            protected = header if alias is None else body
            for number, pop in enumerate(pops):
                cursor = pop + 1
                if alias is not None:
                    if not _erase_matches(instructions, cursor, alias, store):
                        raise ValueError("Terminal handler leaf does not erase alias")
                    cursor += 3
                item = instructions[cursor]
                if item.opname == "RETURN_CONST" and item.argval is None:
                    cursor += 1
                elif (
                    item.opname in _NONE_LOADS
                    and item.argval is None
                    and instructions[cursor + 1].opname == "RETURN_VALUE"
                ):
                    cursor += 2
                else:
                    raise ValueError("Terminal handler leaf is not a None return")
                limit = pops[number + 1] if number + 1 < len(pops) else leaf_end
                if cursor > limit or number + 1 == len(pops) and cursor != leaf_end:
                    raise ValueError("Terminal handler leaves overlap or escape")
                _edge(
                    edges,
                    instructions,
                    protected,
                    pop,
                    cleanup if alias is None else failure,
                )
                for index in range(pop, pop + (4 if alias is not None else 1)):
                    masked[index] = replace(masked[index], opname="NOP")
                protected = cursor
            if alias is not None:
                _edge(edges, instructions, failure, following, cleanup)
            handlers.append(
                Handler(
                    heading,
                    body,
                    render_start,
                    pops[0],
                    leaf_end,
                    leaf_end,
                    False,
                    False,
                    True,
                )
            )
            if following == cleanup:
                break
            header = cursor = following
            continue
        pop = pops[0]
        swapped = pop > body and (
            instructions[pop - 1].opname,
            instructions[pop - 1].arg,
        ) == ("SWAP", 2)
        masked[pop] = replace(masked[pop], opname="NOP")
        if swapped:
            masked[pop - 1] = replace(masked[pop - 1], opname="NOP")
        continuation, end = pop + 1, following
        if alias is None:
            _edge(edges, instructions, header, pop, cleanup)
        else:
            failure = following - 4
            if (
                failure < continuation + 3
                or not _erase_matches(instructions, continuation, alias, store)
                or not _erase_matches(instructions, failure, alias, store)
                or (instructions[following - 1].opname, instructions[following - 1].arg)
                != ("RERAISE", 1)
            ):
                raise ValueError("Exception alias is not cleared on both exits")
            for index in range(continuation, continuation + 3):
                masked[index] = replace(masked[index], opname="NOP")
            _edge(edges, instructions, header, body, cleanup)
            protected_end = pop - 1 if swapped else pop
            _edge(edges, instructions, body, protected_end, failure)
            if swapped:
                _edge(edges, instructions, protected_end, pop, cleanup)
            _edge(edges, instructions, failure, following, cleanup)
            continuation += 3
            end = failure
        handlers.append(
            Handler(heading, body, render_start, pop, continuation, end, swapped)
        )
        if following == cleanup:
            break
        header = cursor = following
    if not handlers:
        raise ValueError("No handlers recovered")
    return handlers, tuple(masked), _merged(edges)


def _join(instructions, offsets, start, end, stop, first):
    tail = instructions[start:end]
    if len(tail) == 1 and tail[0].opname in JUMPS:
        result = offsets[tail[0].jump_target]
        if stop <= result < first:
            return result
    expected = [signature(item) for item in tail]
    result = first - len(expected)
    if (
        expected
        and stop <= result
        and [signature(item) for item in instructions[result:first]] == expected
    ):
        return result
    return None


def render_handler_graph(instructions, entries, render, *, held_return=False):
    """Recover a flat try/except graph; reject unseen cleanup edges, not erase them."""
    primary = [entry for entry in entries if entry.depth == 0 and not entry.lasti]
    secondary = [entry for entry in entries if entry.depth == 1 and entry.lasti]
    if len(primary) != 1 or len(secondary) + 1 != len(entries):
        raise DecompilationError("Exception nested/finally graph not implemented")
    offsets = {item.offset: index for index, item in enumerate(instructions)}
    try:
        region = primary[0]
        start, stop, first = (
            offsets[value] for value in (region.start, region.end, region.target)
        )
        cleanup = len(instructions) - 3
        if (
            not start < stop <= first < cleanup
            or instructions[first].opname != "PUSH_EXC_INFO"
            or [(item.opname, item.arg) for item in instructions[cleanup:]]
            != [("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]
        ):
            raise ValueError("Global exception cleanup not canonical")
        handlers, masked, expected = _parse_handlers(
            instructions, offsets, first, cleanup, render, terminal_returns=True
        )
        actual = _merged(
            [
                (entry.start, entry.end, entry.target, entry.depth, entry.lasti)
                for entry in secondary
            ],
            instructions,
        )
        if actual != expected:
            raise ValueError("Exception handler/alias cleanup graph mismatch")
        prefix = render(instructions, 0, start)
        normal_return = held_return or (
            stop + 1 == first and instructions[stop].opname == "RETURN_VALUE"
        )
        outside, otherwise, bodies = [], [], []
        if normal_return:
            tried = render(instructions, start, first)
            outside_signature = None
            for handler in handlers:
                if handler.raising or handler.terminal_returns:
                    bodies.append(render(masked, handler.render_start, handler.end))
                    continue
                if handler.swapped or handler.body == handler.pop:
                    bodies.append(render(masked, handler.render_start, handler.end))
                else:
                    try:
                        body = render(masked, handler.render_start, handler.pop)
                    except UnbalancedStackError:
                        bodies.append(render(masked, handler.render_start, handler.end))
                        continue
                    bodies.append(body)
                    tail = [
                        signature(item)
                        for item in instructions[handler.continuation : handler.end]
                    ]
                    if outside_signature is not None and outside_signature != tail:
                        raise ValueError("Handler continuations do not agree")
                    outside_signature = tail
                    outside = render(instructions, handler.continuation, handler.end)
        else:
            joins = set()
            for handler in handlers:
                if handler.raising or handler.terminal_returns:
                    bodies.append(render(masked, handler.render_start, handler.end))
                    continue
                join = _join(
                    instructions,
                    offsets,
                    handler.continuation,
                    handler.end,
                    stop,
                    first,
                )
                if join is None:
                    if not (handler.swapped or handler.body == handler.pop):
                        raise ValueError("Handler continuation not aligned")
                    bodies.append(render(masked, handler.render_start, handler.end))
                else:
                    joins.add(join)
                    bodies.append(render(masked, handler.render_start, handler.pop))
            if len(joins) > 1:
                raise ValueError("Multiple exception continuation joins")
            join = next(iter(joins), stop)
            tried = render(instructions, start, stop)
            otherwise = render(instructions, stop, join)
            outside = render(instructions, join, first)
        result = prefix + ["try:\n" + block(tried)]
        result.extend(
            handler.heading + "\n" + block(body)
            for handler, body in zip(handlers, bodies, strict=True)
        )
        if otherwise:
            result.append("else:\n" + block(otherwise))
        return result + outside
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Exception handler graph not implemented: {exc}"
        ) from exc
