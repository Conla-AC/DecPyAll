"""Shared recognition helpers; final verification still compares raw bytecode."""

import textwrap

from pydecall.validation.recompile import constant_key

JUMPS = {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT", "JUMP_FORWARD"}


def block(lines):
    return textwrap.indent("\n".join(lines) if lines else "pass", "    ")


def signature(instruction):
    if instruction.opname in {"SOURCE_BLOCK", "RETURN_BLOCK", "RAISE_BLOCK"}:
        return instruction.opname, tuple(instruction.argval)
    if instruction.opname in {"LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_FAST_CHECK"}:
        return "local", instruction.argval
    if instruction.opname in {"LOAD_CONST", "LOAD_SMALL_INT", "LOAD_COMMON_CONSTANT"}:
        return "constant", constant_key(instruction.argval)
    return instruction.opname, instruction.arg
