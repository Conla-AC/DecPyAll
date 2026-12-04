"""Recognize assertion-only failure paths without calling AssertionError."""

import sys

from pydecall.core.errors import DecompilationError


def assertion_message(items, begin, finish, render):
    while begin < finish and items[begin].opname in {"NOT_TAKEN", "NOP"}:
        begin += 1
    while finish > begin and items[finish - 1].opname in {"NOT_TAKEN", "NOP"}:
        finish -= 1
    if begin >= finish:
        return None
    first = items[begin]
    legacy_global = (
        sys.version_info[:2] < (3, 9)
        and first.opname == "LOAD_GLOBAL"
        and first.argval == "AssertionError"
    )
    if not (
        first.opname == "LOAD_ASSERTION_ERROR"
        or legacy_global
        or (
            first.opname == "LOAD_COMMON_CONSTANT" and first.argrepr == "AssertionError"
        )
    ):
        return None
    if (items[finish - 1].opname, items[finish - 1].arg) != ("RAISE_VARARGS", 1):
        if legacy_global:
            return None
        raise DecompilationError("Assertion failure path does not raise")
    if begin + 2 == finish:
        return ""
    if (items[finish - 2].opname, items[finish - 2].arg) not in {
        ("CALL", 0),
        ("CALL_FUNCTION", 1),
    }:
        if legacy_global:
            return None
        raise DecompilationError("Assertion message call shape differs")
    return ", " + render(begin + 1, finish - 2)
