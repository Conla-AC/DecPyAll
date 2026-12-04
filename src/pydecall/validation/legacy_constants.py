"""Keep historical constant types distinct across xdis portable code objects."""

from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import constant_key


def legacy_constant_key(value, code_key):
    if hasattr(value, "co_code"):
        return code_key(value)
    if type(value) is tuple:
        return "tuple", tuple(legacy_constant_key(item, code_key) for item in value)
    if type(value) is frozenset:
        return "frozenset", frozenset(
            legacy_constant_key(item, code_key) for item in value
        )
    if type(value).__module__ == "xdis.cross_types":
        from xdis.cross_types import LongTypeForPython3, UnicodeForPython3

        if type(value) is UnicodeForPython3 and type(value.value) is bytes:
            return "python2_unicode_utf8", value.value
        if type(value) is LongTypeForPython3 and type(value.value) is int:
            return "python2_long", value.value
        raise DecompilationError("Unrecognized historical constant representation")
    return constant_key(value)
