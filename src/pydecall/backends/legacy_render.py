"""Render portable legacy constants on a copy, never patch dependency globals."""

import copy
import io
import types
from functools import lru_cache

from pydecall.backends.legacy_docstrings import restore_docstring_literals
from pydecall.core.errors import DecompilationError


class _ByteLiteral(str):
    def __new__(cls, value: bytes, prefix: str):
        result = str.__new__(cls, value.decode("latin-1"))
        result.raw_bytes = value
        result.prefix = prefix
        return result

    def __init__(self, value, prefix):
        pass

    def __repr__(self):
        return self.prefix + repr(self.raw_bytes)[1:]


@lru_cache(maxsize=1)
def _unicode_literal_type():
    from xdis.cross_types import UnicodeForPython3

    class UnicodeLiteral(UnicodeForPython3):
        def __new__(cls, value):
            if type(value) is not bytes:
                raise DecompilationError("Unknown portable Unicode payload")
            return str.__new__(cls, value.decode("utf-8", errors="surrogatepass"))

        def __repr__(self):
            return "u" + ascii(str.__str__(self))

        def __str__(self):
            return str.__str__(self)

    return UnicodeLiteral


def render_copy(value, version, memo=None):
    """Copy code/constant containers; change only the Unicode source renderer."""
    from xdis.cross_types import LongTypeForPython3, UnicodeForPython3

    if memo is None:
        memo = {}
    if id(value) in memo:
        return memo[id(value)]
    if type(value) is UnicodeForPython3:
        result = _unicode_literal_type()(value.value)
    elif type(value) is LongTypeForPython3:
        result = LongTypeForPython3(value.value)
    elif version[0] < 3 and type(value) in {str, bytes}:
        raw = value.encode("utf-8") if type(value) is str else value
        result = _ByteLiteral(raw, "b" if version >= (2, 6) else "")
    elif hasattr(value, "co_code"):
        if isinstance(value, types.CodeType):
            result = value.replace(
                co_consts=tuple(
                    render_copy(item, version, memo) for item in value.co_consts
                )
            )
        else:
            result = copy.copy(value)
            if result is value:
                raise DecompilationError("Portable code copy aliases original")
            memo[id(value)] = result
            result.co_consts = tuple(
                render_copy(item, version, memo) for item in value.co_consts
            )
    elif type(value) is tuple:
        result = tuple(render_copy(item, version, memo) for item in value)
    elif type(value) is frozenset:
        result = frozenset(render_copy(item, version, memo) for item in value)
    else:
        result = value
    memo[id(value)] = result
    return result


@lru_cache(maxsize=1)
def _walker_type():
    from uncompyle6.semantics.pysource import SourceWalker

    class LiteralWalker(SourceWalker):
        def n_LOAD_CONST(self, node):
            literal_types = (_ByteLiteral, _unicode_literal_type())
            value = node.pattr
            if not isinstance(value, literal_types):
                value = node.attr
            if isinstance(value, literal_types):
                self.write(repr(value))
                self.prune()
            else:
                super().n_LOAD_CONST(node)

        def n_docstring(self, node):
            value = node[0].attr
            if isinstance(value, (_ByteLiteral, _unicode_literal_type())):
                self.println(self.indent, repr(value))
                self.prune()
            else:
                super().n_docstring(node)

    return LiteralWalker


def render_legacy_source(
    code, version, *, timestamp=None, magic_int=None, source_size=None
):
    try:
        from uncompyle6.semantics.pysource import SourceWalker, code_deparse
    except ImportError as exc:
        raise DecompilationError("Legacy rendering requires PyDecAll[legacy]") from exc

    output = io.StringIO()
    copied = render_copy(code, version)
    code_deparse(
        copied,
        version=version,
        out=output,
        code_objects={},
        walker=_walker_type() if version[0] == 2 else SourceWalker,
    )
    body = output.getvalue()
    if version[0] == 2:
        body = restore_docstring_literals(
            body, copied, (_ByteLiteral, _unicode_literal_type())
        )
    headers = [
        "# -*- coding: utf-8 -*-",
        "# PyDecAll legacy rendering via uncompyle6",
        f"# Target bytecode series: {version!r}; magic: {magic_int!r}",
        f"# Original filename: {ascii(code.co_filename)}",
        f"# Original timestamp: {timestamp!r}; source size: {source_size!r}",
    ]
    return "\n".join(headers) + "\n" + body + "\n"
