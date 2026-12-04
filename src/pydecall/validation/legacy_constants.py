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
    if type(value) is dict:
        # Python 1.0/1.1 put the fast-local name/index mapping in co_consts.
        return "historical_dict", tuple(
            (legacy_constant_key(key, code_key), legacy_constant_key(item, code_key))
            for key, item in value.items()
        )
    if type(value).__module__ == "xdis.cross_types":
        from xdis.cross_types import LongTypeForPython3, UnicodeForPython3

        if type(value) is UnicodeForPython3 and type(value.value) is bytes:
            return "python2_unicode_utf8", value.value
        if type(value) is LongTypeForPython3 and type(value.value) is int:
            return "python2_long", value.value
        raise DecompilationError("Unrecognized historical constant representation")
    return constant_key(value)
