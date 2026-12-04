"""Recognize assertion-only failure paths without calling AssertionError."""

from pydecall.core.errors import DecompilationError


def assertion_message(items, begin, finish, render):
    while begin < finish and items[begin].opname == "NOT_TAKEN":
        begin += 1
    if begin >= finish:
        return None
    first = items[begin]
    if not (
        first.opname == "LOAD_ASSERTION_ERROR"
        or (
            first.opname == "LOAD_COMMON_CONSTANT" and first.argrepr == "AssertionError"
        )
    ):
        return None
    if (items[finish - 1].opname, items[finish - 1].arg) != ("RAISE_VARARGS", 1):
        raise DecompilationError("Assertion failure path does not raise")
    if begin + 2 == finish:
        return ""
    if (items[finish - 2].opname, items[finish - 2].arg) != ("CALL", 0):
        raise DecompilationError("Assertion message call shape differs")
    return ", " + render(begin + 1, finish - 2)
