"""Render portable legacy constants on a copy, never patch dependency globals."""

import copy
import io
import sys
import types
from contextlib import redirect_stdout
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
            if version < (1, 3):
                raw = bytes(value.co_code)
                offset = 0
                local_names = None
                while offset + 3 <= len(raw):
                    opcode = raw[offset]
                    if opcode == 123:
                        slot = raw[offset + 1] | raw[offset + 2] << 8
                        if slot < len(value.co_consts):
                            layout = value.co_consts[slot]
                            if type(layout) is dict and sorted(layout.values()) == list(
                                range(len(layout))
                            ):
                                local_names = tuple(
                                    name
                                    for name, _ in sorted(
                                        layout.items(), key=lambda pair: pair[1]
                                    )
                                )
                            elif type(layout) is tuple and all(
                                type(name) is str for name in layout
                            ):
                                local_names = layout
                    if opcode in {94, 99}:
                        count = raw[offset + 1] | raw[offset + 2] << 8
                        if local_names is not None and count <= len(local_names):
                            result.co_varnames = local_names
                            result.co_argcount = count
                            result.co_nlocals = len(local_names)
                            if opcode == 99:
                                result.co_flags |= 4
                        break
                    if opcode not in {127, 123}:
                        break
                    offset += 3
    elif type(value) is tuple:
        result = tuple(render_copy(item, version, memo) for item in value)
    elif type(value) is frozenset:
        result = frozenset(render_copy(item, version, memo) for item in value)
    else:
        result = value
    memo[id(value)] = result
    return result


@lru_cache(maxsize=1)
def _deparser():
    from uncompyle6.scanner import get_scanner
    from uncompyle6.semantics.pysource import code_deparse

    def target_scanner(version, **options):
        scanner = get_scanner(version, **options)
        token_type, opc = scanner.Token, scanner.opc

        class TargetToken(token_type):
            def __init__(self, *args, **kwargs):
                if len(args) < 8 and kwargs.get("opc") is None:
                    kwargs["opc"] = opc
                elif len(args) >= 8 and args[7] is None:
                    args = args[:7] + (opc,) + args[8:]
                super().__init__(*args, **kwargs)

        scanner.setTokenClass(TargetToken)

        def scoped(function):
            namespace = dict(function.__globals__, Token=TargetToken)
            clone = types.FunctionType(
                function.__code__,
                namespace,
                function.__name__,
                function.__defaults__,
                function.__closure__,
            )
            clone.__kwdefaults__ = function.__kwdefaults__
            return clone

        for name in ("ingest", "parent_ingest"):
            method = getattr(scanner, name, None)
            if (
                isinstance(method, types.MethodType)
                and "Token" in method.__code__.co_names
            ):
                setattr(
                    scanner, name, types.MethodType(scoped(method.__func__), scanner)
                )
        if version[0] == 1:
            from uncompyle6.scanners.scanner26 import Scanner26

            ingest26 = scoped(Scanner26.ingest)

            def parent_ingest(co, classname=None, code_objects=None, show_asm=None):
                tokens, customize = ingest26(
                    scanner, co, classname, code_objects or {}, show_asm
                )
                for token in tokens:
                    if token.op == scanner.opc.UNPACK_LIST:
                        token.kind = f"UNPACK_LIST_{token.attr}"
                return tokens, customize

            scanner.parent_ingest = parent_ingest
        if version in {(1, 3), (1, 4)}:
            original_ingest = scanner.ingest

            def ingest(*args, **kwargs):
                # These releases already use co_varnames for fast locals.
                saved = scanner.version
                scanner.version = (1, 5)
                try:
                    return original_ingest(*args, **kwargs)
                finally:
                    scanner.version = saved

            scanner.ingest = ingest
        return scanner

    # Dependency injection in a private namespace: upstream module globals,
    # Token defaults and other concurrent callers remain unchanged. In
    # particular, foreign tokens never fall back to the host's opcode table.
    namespace = dict(code_deparse.__globals__, get_scanner=target_scanner)
    function = types.FunctionType(
        code_deparse.__code__,
        namespace,
        code_deparse.__name__,
        code_deparse.__defaults__,
        code_deparse.__closure__,
    )
    function.__kwdefaults__ = code_deparse.__kwdefaults__
    return function


@lru_cache(maxsize=1)
def _walker_type():
    from uncompyle6.semantics.pysource import SourceWalker

    def scoped(function, token, memo):
        if function in memo:
            return memo[function]
        namespace = dict(function.__globals__, Token=token)
        result = types.FunctionType(
            function.__code__,
            namespace,
            function.__name__,
            function.__defaults__,
            function.__closure__,
        )
        result.__kwdefaults__ = function.__kwdefaults__
        memo[function] = result
        for name in function.__code__.co_names:
            child = namespace.get(name)
            if isinstance(child, types.FunctionType) and child.__module__.startswith(
                "uncompyle6.semantics."
            ):
                namespace[name] = scoped(child, token, memo)
        return result

    def bind_methods(instance, token, memo):
        seen = set()
        for owner in type(instance).__mro__:
            for name, function in vars(owner).items():
                if name in seen:
                    continue
                seen.add(name)
                if isinstance(function, types.FunctionType) and (
                    "Token" in function.__code__.co_names
                    or name in {"make_function", "transform"}
                ):
                    setattr(
                        instance,
                        name,
                        types.MethodType(scoped(function, token, memo), instance),
                    )

    class LiteralWalker(SourceWalker):
        def __init__(self, version, out, scanner, **options):
            memo = {}
            scoped(SourceWalker.__init__, scanner.Token, memo)(
                self, version, out, scanner, **options
            )
            bind_methods(self, scanner.Token, memo)
            bind_methods(self.treeTransform, scanner.Token, memo)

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
        # Older optional dependencies print diagnostics during their first
        # import. Keep those diagnostics off the CLI's source/JSON stream.
        with redirect_stdout(sys.stderr):
            deparser = _deparser()
    except ImportError as exc:
        raise DecompilationError("Legacy rendering requires PyDecAll[legacy]") from exc

    output = io.StringIO()
    copied = render_copy(code, version)
    deparser(
        copied,
        # These releases share the supported neighboring scanner's instruction
        # dialect. Validation still uses the actual selected target compiler.
        version={(1, 2): (1, 1), (2, 0): (2, 1)}.get(version, version),
        out=output,
        code_objects={},
        walker=_walker_type(),
    )
    body = output.getvalue()
    if version < (1, 3):
        from pydecall.backends.early_parameters import restore_early_parameters

        body = restore_early_parameters(body, copied)
    if version[0] == 2:
        body = restore_docstring_literals(
            body, copied, (_ByteLiteral, _unicode_literal_type())
        )
    if version < (2, 4):
        from pydecall.backends.legacy_layout import strip_compiler_returns

        body = strip_compiler_returns(body)
    headers = [
        "# -*- coding: utf-8 -*-",
        "# PyDecAll legacy rendering via uncompyle6",
        f"# Target bytecode series: {version!r}; magic: {magic_int!r}",
        f"# Original filename: {ascii(code.co_filename)}",
        f"# Original timestamp: {timestamp!r}; source size: {source_size!r}",
    ]
    return "\n".join(headers) + "\n" + body + "\n"
