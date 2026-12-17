"""Retain limited integer-folding provenance when unused operands remain in metadata."""

from dataclasses import replace

PREFIX = "SOURCE_FOLDED_INT:"


def annotate_integer_origins(code, instructions):
    constants = code.co_consts
    used = {item.arg for item in instructions if item.opname == "LOAD_CONST"}
    retained = [
        value
        for index, value in enumerate(constants)
        if type(value) is int and index not in used
    ]
    small = [item for item in instructions if item.opname == "LOAD_SMALL_INT"]
    if len(retained) == 1 and len(small) > 1 and hasattr(code, "co_positions"):
        # Prefer a unique source span wider than the decimal spelling. The
        # positions are only a hint for folded expressions, not a proof.
        positions = tuple(code.co_positions())
        wider = []
        for item in small:
            line, end_line, col, end_col = positions[item.offset // 2]
            if (
                line == end_line
                and col is not None
                and end_col is not None
                and end_col - col > len(str(item.argval))
            ):
                wider.append(item)
        if len(wider) == 1:
            small = wider
    if (
        len(retained) == len(small) == 1
        and retained[0] != small[0].argval
        and abs(retained[0]).bit_length() <= 128
        and abs(small[0].argval - retained[0]) <= 255
    ):
        # New compilers retain an original integer operand even when replacing
        # the result with LOAD_SMALL_INT. Rebuild one bounded candidate; the
        # complete co_consts and code must still survive exact recompilation.
        anchor, result = retained[0], small[0]
        expression = f"({anchor} + {result.argval - anchor})"
        return tuple(
            replace(item, argrepr=PREFIX + expression) if item is result else item
            for item in instructions
        )
    retained_two = any(
        type(value) is int and value == 2 and index not in used
        for index, value in enumerate(constants)
    )
    if not retained_two:
        return instructions
    projected = []
    for item in instructions:
        value = item.argval
        if item.opname == "LOAD_CONST" and type(value) is int and value > 255:
            power = value + 1
            if power & (power - 1) == 0 and 1 < power.bit_length() - 1 <= 128:
                expression = f"(2 ** {power.bit_length() - 1} - 1)"
                item = replace(item, argrepr=PREFIX + expression)
        projected.append(item)
    return tuple(projected)
