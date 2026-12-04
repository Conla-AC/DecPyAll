"""Retain limited integer-folding provenance when unused operands remain in metadata."""

from dataclasses import replace

PREFIX = "SOURCE_FOLDED_INT:"


def annotate_integer_origins(code, instructions):
    constants = code.co_consts
    used = {item.arg for item in instructions if item.opname == "LOAD_CONST"}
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
