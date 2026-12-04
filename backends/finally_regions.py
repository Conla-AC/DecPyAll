"""Recognize duplicated finalizers without discarding unwinding metadata."""

from dataclasses import replace

from pydecall.backends.exception_common import block, signature
from pydecall.core.errors import DecompilationError, UnbalancedStackError


def _parts(item):
    if item.opname in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}:
        return []
    if item.opname in {"LOAD_FAST_LOAD_FAST", "LOAD_FAST_BORROW_LOAD_FAST_BORROW"}:
        return [("local", name) for name in item.argval]
    if item.opname == "STORE_FAST_LOAD_FAST":
        return [("store_local", item.argval[0]), ("local", item.argval[1])]
    if item.opname == "STORE_FAST":
        return [("store_local", item.argval)]
    return [signature(item)]


def _normal_boundary(instructions, start, handler, expected):
    if not expected:
        return start, instructions
    while (
        start < handler
        and instructions[start].opname in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        and _parts(instructions[start])[:1] != expected[:1]
    ):
        start += 1
    expanded = []
    for index in range(start, handler):
        parts = _parts(instructions[index])
        expanded.extend(
            (index, part, len(parts), key) for part, key in enumerate(parts)
        )
        if len(expanded) >= len(expected):
            break
    if [item[3] for item in expanded[: len(expected)]] != expected:
        raise ValueError("Normal and exceptional finalizer copies differ")
    index, part, count, _ = expanded[len(expected) - 1]
    if part == count - 1:
        return index + 1, instructions
    if instructions[index].opname == "STORE_FAST_LOAD_FAST" and part == 0:
        masked = list(instructions)
        # Only the store belongs to finally; preserve the fused continuation load.
        masked[index] = replace(
            instructions[index],
            opname="LOAD_FAST",
            argval=instructions[index].argval[1],
        )
        return index, tuple(masked)
    raise ValueError("Finalizer boundary splits an unsupported fused instruction")


def render_finally_region(instructions, entries, render):
    """Recover one always-reraising finalizer; raw-table verification is mandatory."""
    primary = [entry for entry in entries if entry.depth == 0 and not entry.lasti]
    secondary = [entry for entry in entries if entry.depth == 1 and entry.lasti]
    if len(entries) != 2 or len(primary) != 1 or len(secondary) != 1:
        raise DecompilationError("Exception finally graph not implemented")
    offsets = {item.offset: index for index, item in enumerate(instructions)}
    try:
        protected = primary[0]
        start, stop, handler = (
            offsets[value]
            for value in (protected.start, protected.end, protected.target)
        )
        cleanup = len(instructions) - 3
        reraising = cleanup - 1
        if (
            not start < stop <= handler < reraising
            or instructions[handler].opname != "PUSH_EXC_INFO"
            or [(item.opname, item.arg) for item in instructions[reraising:]]
            != [("RERAISE", 0), ("COPY", 3), ("POP_EXCEPT", None), ("RERAISE", 1)]
            or (secondary[0].start, secondary[0].end, secondary[0].target)
            != (
                instructions[handler].offset,
                instructions[cleanup].offset,
                instructions[cleanup].offset,
            )
        ):
            raise ValueError("Finally unwind graph does not match canonical cleanup")
        branched = any(
            item.jump_target is not None or (item.opname, item.arg) == ("RERAISE", 0)
            for item in instructions[handler + 1 : reraising]
        )
        if branched and stop != handler:
            from pydecall.backends.finally_branches import render_branched_finally

            return render_branched_finally(
                instructions,
                start,
                stop,
                handler,
                cleanup,
                render,
                _parts,
            )
        prefix = render(instructions, 0, start)
        finalizer = render(instructions, handler + 1, reraising)
        if stop == handler:
            # A raising try body has no normal path, hence no duplicated finalizer.
            active = [
                item
                for item in instructions[start:stop]
                if item.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
            ]
            if not active or active[-1].opname not in {"RAISE_VARARGS", "RAISE_BLOCK"}:
                raise ValueError("No normal finalizer copy and no raising body")
            tried, outside = render(instructions, start, stop), []
        else:
            expected = [
                key
                for item in instructions[handler + 1 : reraising]
                for key in _parts(item)
            ]
            continuation, masked = _normal_boundary(
                instructions, stop, handler, expected
            )
            try:
                tried = render(instructions, start, stop)
            except UnbalancedStackError:
                exits = [
                    item
                    for item in masked[continuation:handler]
                    if item.opname not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
                ]
                if len(exits) != 1 or exits[0].opname != "RETURN_VALUE":
                    raise ValueError(
                        "Held try return value has no matching return exit"
                    ) from None
                tried = render(instructions, start, stop, tail_return=True)
                outside = []
            else:
                outside = render(masked, continuation, handler)
        return (
            prefix
            + ["try:\n" + block(tried), "finally:\n" + block(finalizer)]
            + outside
        )
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"Exception finally region not implemented: {exc}"
        ) from exc
