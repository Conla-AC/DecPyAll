"""Render portable legacy constants on a copy, never patch dependency globals."""

import copy
import io
import sys
import types
from functools import lru_cache

from pydecall.backends.legacy_complex import ComplexLiteral, complex_literal
from pydecall.backends.legacy_docstrings import restore_docstring_literals
from pydecall.core.errors import DecompilationError
from pydecall.core.legacy_dependencies import ensure_legacy_dependencies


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


def render_copy(value, version, memo=None, constants=(), index=None):
    """Copy code/constant containers; preserve their target literal spelling."""
    ensure_legacy_dependencies()
    from xdis.cross_types import LongTypeForPython3, UnicodeForPython3

    if memo is None:
        memo = {}
    if type(value) is complex:
        return ComplexLiteral(value, complex_literal(value, constants, index))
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
                    render_copy(item, version, memo, value.co_consts, index)
                    for index, item in enumerate(value.co_consts)
                )
            )
        else:
            result = copy.copy(value)
            if result is value:
                raise DecompilationError("Portable code copy aliases original")
            memo[id(value)] = result
            result.co_consts = tuple(
                render_copy(item, version, memo, value.co_consts, index)
                for index, item in enumerate(value.co_consts)
            )
            if version < (1, 3):
                if result.co_name is None:
                    # Recognition copy only: exact verification retains the
                    # historical None name from the input and rebuilt code.
                    result.co_name = "<lambda>"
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
        result = tuple(render_copy(item, version, memo, constants) for item in value)
    elif type(value) is frozenset:
        result = frozenset(
            render_copy(item, version, memo, constants) for item in value
        )
    else:
        result = value
    memo[id(value)] = result
    return result


@lru_cache(maxsize=1)
def _deparser():
    ensure_legacy_dependencies()
    from uncompyle6.scanner import get_scanner
    from uncompyle6.semantics.pysource import code_deparse

    def target_scanner(version, **options):
        scanner = get_scanner(version, **options)
        token_type, opc = scanner.Token, scanner.opc

        class TargetTokenType(type(token_type)):
            def __instancecheck__(cls, value):
                # Parser reductions also create base tokens. Preserve the
                # dependency's recognition checks while injecting constructors
                # with the target opcode table in this private namespace.
                return isinstance(value, token_type)

        class TargetToken(token_type, metaclass=TargetTokenType):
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
                if version < (1, 3):
                    for index, token in enumerate(tokens[1:-1], 1):
                        if (
                            token.kind == "UNARY_CALL"
                            and tokens[index - 1].kind == "BUILD_FUNCTION"
                            and tokens[index + 1].kind == "BUILD_CLASS"
                        ):
                            # Before 1.3 the compiler invoked the class body
                            # with UNARY_CALL; the parser names this zero-arg call.
                            token.kind = "CALL_FUNCTION_0"
                            token.attr = token.pattr = 0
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
    ensure_legacy_dependencies()
    from uncompyle6.semantics.pysource import SourceWalker
    from uncompyle6.util import better_repr

    def literal_repr(value, version):
        if isinstance(value, ComplexLiteral):
            return repr(value)
        if isinstance(value, tuple):
            body = ", ".join(literal_repr(item, version) for item in value)
            return "(" + body + (",)" if len(value) == 1 else ")")
        return better_repr(value, version)

    def scoped(function, token, memo):
        if function in memo:
            return memo[function]
        namespace = dict(function.__globals__, Token=token)
        if "better_repr" in namespace:
            namespace["better_repr"] = literal_repr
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
                    or "better_repr" in function.__code__.co_names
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
            if version < (1, 3):
                from uncompyle6.parser import nop_func

                self.p.addRule("lambda_body ::= LOAD_LAMBDA BUILD_FUNCTION", nop_func)
                self.p.addRule("args ::= UNPACK_ARG", nop_func)
                self.p.addRule("args_store ::= STORE_NAME*", nop_func)
                self.p.addRule(
                    "mkfunc ::= expr LOAD_CODE BUILD_FUNCTION SET_FUNC_ARGS", nop_func
                )
                self.p.addRule(
                    "lambda_body ::= expr LOAD_LAMBDA BUILD_FUNCTION SET_FUNC_ARGS",
                    nop_func,
                )
            if version <= (2, 1):
                self.TABLE_DIRECT["importmultiple"] = ("%|import %c%c\n", 2, 3)
                self.TABLE_DIRECT["imports_cont"] = ("%C", (0, sys.maxsize, ""))
            if version == (3, 0):
                from uncompyle6.parser import nop_func

                self.p.addRule(
                    "dict_comp_iter ::= expr jmp_false dict_comp_iter "
                    "JUMP_BACK COME_FROM POP_TOP",
                    nop_func,
                )
                self.p.addRule(
                    "dict_comp_iter ::= expr jmp_true dict_comp_iter "
                    "JUMP_BACK COME_FROM POP_TOP",
                    nop_func,
                )
            bind_methods(self, scanner.Token, memo)
            bind_methods(self.treeTransform, scanner.Token, memo)

        def n_LOAD_CONST(self, node):
            literal_types = (_ByteLiteral, _unicode_literal_type(), ComplexLiteral)
            value = node.pattr
            if not isinstance(value, literal_types):
                value = node.attr
            if isinstance(value, literal_types):
                self.write(repr(value))
                self.prune()
            else:
                super().n_LOAD_CONST(node)

        def make_function(
            self, node, is_lambda, nested=1, code_node=None, annotate=None
        ):
            if self.version < (1, 3) and node[-1] == "SET_FUNC_ARGS":
                from pydecall.backends.legacy_early_functions import (
                    render_early_defaults,
                )

                return render_early_defaults(self, node, is_lambda, code_node)
            function = scoped(SourceWalker.make_function, self.scanner.Token, {})
            return function(self, node, is_lambda, nested, code_node, annotate)

        def n_lambda_body(self, node):
            if self.version < (1, 3) and node[-1] == "SET_FUNC_ARGS":
                code_node = next(item for item in node if item == "LOAD_LAMBDA")
                self.make_function(node, is_lambda=True, code_node=code_node)
                self.prune()
            super().n_lambda_body(node)

        def n_alias(self, node):
            if self.version <= (2, 1) and len(node) in {2, 3} and node[-1] == "store":
                original, assigned = node[0].pattr, node[-1][0].pattr
                self.write(original)
                if assigned != original and not original.startswith(assigned + "."):
                    self.write(" as ", assigned)
                self.prune()
            super().n_alias(node)

        def n_slice2(self, node):
            if len(node) == 3 and node[-1] == "BUILD_SLICE_2":
                self.write_slice(node, 2)
                self.prune()
            self.default(node)

        def n_slice3(self, node):
            if len(node) == 4 and node[-1] == "BUILD_SLICE_3":
                self.write_slice(node, 3)
                self.prune()
            self.default(node)

        def n_build_slice3(self, node):
            # An explicit None step still requires BUILD_SLICE_3. Omitting it
            # changes executable bytes and stack size on 3.2 and later.
            self.write_slice(node, 3)
            self.prune()

        def write_slice(self, node, count):
            previous = self.prec
            self.prec = 100
            for index, item in enumerate(node[:count]):
                if index:
                    self.write(":")
                if count == 3 and index == 2 or not item.isNone():
                    self.preorder(item)
            self.prec = previous

        def n_tuple(self, node):
            if any(
                item == "expr"
                and item[0].kind in {"slice2", "slice3"}
                and item[0][-1].kind in {"BUILD_SLICE_2", "BUILD_SLICE_3"}
                for item in node[:-1]
            ):
                previous = self.prec
                self.prec = 100
                self.template_engine(("%C", (0, len(node) - 1, ", ")), node)
                self.prec = previous
                if len(node) == 2:
                    self.write(",")
                self.prune()
            super().n_tuple(node)

        def n_list_for(self, node):
            collection = node[0]
            if collection == "expr_or_arg" and len(collection) == 1:
                collection = collection[0]
            if collection == "expr" and collection[0] == "get_iter":
                copied = copy.copy(node)
                copied[0] = collection[0][0]
                node = copied
            self.default(node)

        def n_list_comp(self, node):
            if self.version == (3, 0):
                from pydecall.backends.legacy_comp30 import render_list30

                render_list30(self, node)
                self.prune()
            super().n_list_comp(node)

        def n_dict_comp(self, node):
            if self.version == (3, 0):
                from pydecall.backends.legacy_comp30 import render_dict30

                render_dict30(self, node)
                self.prune()
            super().n_dict_comp(node)

        def n_yield_from(self, node):
            if (
                self.version == (3, 3)
                and node[0] == "expr"
                and node[0][0] == "get_iter"
            ):
                self.template_engine(("yield from %c", (0, "expr")), node[0][0])
                self.prune()
            self.default(node)

        def build_ast(self, *args, **options):
            function = scoped(SourceWalker.build_ast, self.scanner.Token, {})
            tree = function(self, *args, **options)
            if (2, 0) <= self.version <= (2, 6):
                from uncompyle6.parsers.treenode import SyntaxTree

                def restore_append_body(node):
                    if not isinstance(node, SyntaxTree):
                        return
                    if (
                        node == "lc_body"
                        and len(node) in {3, 4}
                        and node[0].kind in {"LOAD_FAST", "LOAD_NAME"}
                        and node[1] == "expr"
                        and (
                            node[-1] == "LIST_APPEND"
                            or (node[-2] == "CALL_FUNCTION_1" and node[-1] == "POP_TOP")
                        )
                    ):
                        del node[0]
                    for child in node:
                        restore_append_body(child)

                restore_append_body(tree)
            if self.version <= (1, 4) and tree == "stmts":
                code = args[2] if len(args) > 2 else options.get("code")
                constants = getattr(code, "co_consts", ())
                has_doc_owner = bool(getattr(code, "co_flags", 0) & 1)
                for index, statement in enumerate(tree):
                    item = statement[0] if statement == "sstmt" else statement
                    if item.kind in {"docstring", "args", "star_args", "varargs"}:
                        has_doc_owner = True
                        continue
                    if (
                        has_doc_owner
                        and item == "doc_junk"
                        and constants
                        and item[0].pattr == constants[0]
                    ):
                        # These compilers emit the leading docstring's
                        # LOAD_CONST/POP_TOP as well as storing __doc__.
                        # Emitting that expression again duplicates the pair.
                        del tree[index]
                    break
            if self.version < (1, 3) and tree == "stmts" and tree:
                header = tree[0]
                if header == "args" and len(header) == 1 and header[0].attr == 0:
                    from uncompyle6.parsers.treenode import SyntaxTree

                    header[:] = [None, header[0], SyntaxTree("args_store", [])]
                if (
                    header.kind in {"args", "star_args", "varargs"}
                    and len(header) == 3
                    and header[2].kind in {"STORE_FAST", "STORE_NAME"}
                ):
                    from uncompyle6.parsers.treenode import SyntaxTree

                    # The parser collapses a singleton args_store, while
                    # make_function1 expects that container to recover names.
                    header[2] = SyntaxTree("args_store", [header[2]])
            return tree

        def n_print_expr_stmt(self, node):
            # Historical expression statements themselves emit PRINT_EXPR;
            # writing a print statement would add PRINT_ITEM/PRINT_NEWLINE.
            self.template_engine(("%|%c\n", 0), node)
            self.prune()

        def n_doc_junk(self, node):
            self.template_engine(("%|%c\n", 0), node)
            self.prune()

        def n_docstring(self, node):
            value = node[0].attr
            if isinstance(value, (_ByteLiteral, _unicode_literal_type())):
                self.println(self.indent, repr(value))
                self.prune()
            else:
                super().n_docstring(node)

        def build_class(self, code):
            function = SourceWalker.build_class
            if (2, 2) <= self.version <= (2, 4):
                namespace = dict(function.__globals__)
                template = namespace["NAME_MODULE"]
                implicit = copy.copy(template)
                implicit[0] = copy.copy(template[0])
                implicit[0][0] = copy.copy(template[0][0])
                # These compilers load the implicit module name globally.
                # Match only the first compiler-generated class statement;
                # an explicit user assignment later in the body remains.
                implicit[0][0].kind = "LOAD_GLOBAL"
                namespace["NAME_MODULE"] = implicit
                function = types.FunctionType(
                    function.__code__,
                    namespace,
                    function.__name__,
                    function.__defaults__,
                    function.__closure__,
                )
            return function(self, code)

    return LiteralWalker


def render_legacy_source(
    code, version, *, timestamp=None, magic_int=None, source_size=None
):
    try:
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
