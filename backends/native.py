"""Conservative structured stack-to-source translation, gated by recompilation."""

from __future__ import annotations
import __future__

import ast
import dis
import inspect
import keyword
import sys
import textwrap
import types
from dataclasses import replace

from pydecall.backends.class_regions import align_class_lines, class_body_instructions
from pydecall.backends.exception_regions import render_exception_region
from pydecall.backends.loop_regions import (
    for_break_regions,
    normal_for_exit,
    while_break_regions,
    while_condition_view,
)
from pydecall.core.compat import dataclass, zip
from pydecall.core.errors import DecompilationError, UnbalancedStackError
from pydecall.frontend.instructions import decode_native
from pydecall.validation.recompile import constant_key

_BUILD_CLASS = object()
_RETURN_REGION = object()


@dataclass(frozen=True, slots=True)
class _Class:
    code: types.CodeType
    bases: tuple[str, ...]
    keywords: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class _Function:
    code: types.CodeType
    defaults: tuple[str, ...] = ()
    kwdefaults: tuple[tuple[str, str], ...] = ()
    decorators: tuple[str, ...] = ()
    annotations: tuple[tuple[str, str], ...] = ()

    def __str__(self):
        if self.code.co_name != "<lambda>" or self.decorators or self.annotations:
            raise DecompilationError("Function cannot be used as an inline expression")
        body = _translate(self.code, module=False)
        wrapped = "def placeholder():\n" + textwrap.indent(body, "    ")
        tree = ast.parse(wrapped)
        statements = tree.body[0].body
        if len(statements) != 1 or not isinstance(statements[0], ast.Return):
            raise DecompilationError("Lambda body is not a single expression")
        expression = ast.get_source_segment(wrapped, statements[0].value)
        if expression is None:
            raise DecompilationError("Lambda expression source span is unavailable")
        parameters = _parameters(self.code, self.defaults, self.kwdefaults)
        return f"(lambda {parameters}: ({expression}))"


@dataclass(frozen=True, slots=True)
class _Cell:
    name: str


@dataclass(frozen=True, slots=True)
class _Closure:
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Tuple:
    items: tuple[str, ...]
    constants: tuple | None = None

    breaks: frozenset[int] = frozenset()

    def __str__(self) -> str:
        spaced = (
            ", ".join(self.items)
            if not self.breaks
            else "".join(
                ((",\n" if i in self.breaks else ", ") if i else "") + item
                for i, item in enumerate(self.items)
            )
        )
        return "(" + spaced + ("," if len(self.items) == 1 else "") + ")"


@dataclass(frozen=True, slots=True)
class _Mapping:
    items: tuple[tuple[str, str], ...]
    multiline: bool = False

    def __str__(self) -> str:
        separator = ",\n" if self.multiline else ", "

        def key_source(key):
            return str(key) if isinstance(key, _ExpressionKey) else repr(key)

        return (
            "{"
            + separator.join(
                f"**{value}"
                if isinstance(key, _UnpackKey)
                else f"{key_source(key)}: {value}"
                for key, value in self.items
            )
            + "}"
        )


@dataclass(frozen=True, slots=True)
class _ExpressionKey:
    source: str

    def __str__(self):
        return self.source


@dataclass(frozen=True, slots=True)
class _UnpackKey:
    pass


@dataclass(frozen=True, slots=True)
class _Set:
    items: tuple[str, ...]

    def __str__(self):
        return "{" + ", ".join(self.items) + "}" if self.items else "{*()}"


def _annotation_items(sequence, code):
    if isinstance(sequence, _Mapping):
        sequence = _Tuple(
            tuple(
                part for name, value in sequence.items for part in (repr(name), value)
            )
        )
    if not isinstance(sequence, _Tuple) or len(sequence.items) % 2:
        raise DecompilationError("Annotations require alternating names and values")
    items = []
    for offset in range(0, len(sequence.items), 2):
        name = ast.literal_eval(sequence.items[offset])
        expression = sequence.items[offset + 1]
        if type(name) is not str or name != "return" and name not in code.co_varnames:
            raise DecompilationError("Annotation name does not match a parameter")
        if code.co_flags & __future__.annotations.compiler_flag:
            expression = ast.literal_eval(expression)
            if type(expression) is not str:
                raise DecompilationError("Future annotation must be a string")
        ast.parse(expression, mode="eval")
        items.append((name, expression))
    if len(dict(items)) != len(items):
        raise DecompilationError("Duplicate annotation names")
    return tuple(items)


def _deferred_annotations(function, target):
    """Recover PEP 649 expressions without evaluating the annotation function."""
    if not isinstance(function, _Function) or function.code.co_name != "__annotate__":
        raise DecompilationError(
            "Deferred annotations require an annotation code object"
        )
    decoded = decode_native(function.code)
    items = decoded.instructions
    begin = 0
    while begin < len(items) and items[begin].opname in {
        "RESUME",
        "COPY_FREE_VARS",
        "MAKE_CELL",
    }:
        begin += 1
    guard = items[begin : begin + 4]
    if not (
        len(guard) == 4
        and guard[0].opname in {"LOAD_FAST", "LOAD_FAST_BORROW"}
        and guard[0].argval == "format"
        and guard[1].argval == 2
        and guard[2].opname == "COMPARE_OP"
        and guard[2].argrepr == ">"
        and guard[3].opname == "POP_JUMP_IF_FALSE"
    ):
        raise DecompilationError("Unknown deferred annotation format guard")
    offsets = {item.offset: i for i, item in enumerate(items)}
    body_start = offsets.get(guard[3].jump_target)
    if body_start is None:
        raise DecompilationError("Unknown deferred annotation body target")
    rejected = [
        item for item in items[begin + 4 : body_start] if item.opname != "NOT_TAKEN"
    ]
    if not (
        len(rejected) == 2
        and rejected[0].opname == "LOAD_COMMON_CONSTANT"
        and rejected[0].argrepr == "NotImplementedError"
        and rejected[1].opname == "RAISE_VARARGS"
        and rejected[1].arg == 1
    ):
        raise DecompilationError("Unknown deferred annotation rejection path")
    annotation_view = list(items)
    for index in range(body_start, len(items)):
        item = items[index]
        if item.opname != "LOAD_FROM_DICT_OR_GLOBALS":
            continue
        if (
            "__classdict__" not in function.code.co_freevars
            or index <= body_start
            or items[index - 1].opname != "LOAD_DEREF"
            or items[index - 1].argval != "__classdict__"
        ):
            raise DecompilationError("Unproven deferred annotation namespace")
        # Compiler-owned class-dictionary lookup is re-created by the enclosing
        # class annotation syntax. Never evaluate the dictionary or annotation.
        annotation_view[index - 1] = replace(items[index - 1], opname="NOP")
        annotation_view[index] = replace(item, opname="LOAD_NAME", arg=None)
    lines = _render(
        tuple(annotation_view), offsets, body_start, len(items), module=False
    )
    tree = ast.parse("def placeholder():\n" + _block(lines))
    body = tree.body[0].body
    if (
        len(body) != 1
        or not isinstance(body[0], ast.Return)
        or not isinstance(body[0].value, ast.Dict)
    ):
        raise DecompilationError(
            "Deferred annotation body must return a literal mapping"
        )
    result = []
    for key, value in zip(body[0].value.keys, body[0].value.values, strict=True):
        if not isinstance(key, ast.Constant) or type(key.value) is not str:
            raise DecompilationError("Deferred annotation name is not a string")
        if key.value != "return" and key.value not in target.co_varnames:
            raise DecompilationError(
                "Deferred annotation name does not match a parameter"
            )
        expression = ast.unparse(value)
        if target.co_flags & __future__.annotations.compiler_flag:
            if not isinstance(value, ast.Constant) or type(value.value) is not str:
                raise DecompilationError("Future annotation must preserve its string")
            expression = value.value
        result.append((key.value, expression))
    if len(dict(result)) != len(result):
        raise DecompilationError("Duplicate deferred annotation names")
    return tuple(result)


@dataclass(frozen=True, slots=True)
class _KeywordExpansion:
    sources: tuple[str, ...]
    prefix: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_mapping(cls, mapping):
        if any(
            type(name) is not str or not name.isidentifier() or keyword.iskeyword(name)
            for name, _ in mapping.items
        ):
            raise DecompilationError("Invalid explicit keyword prefix")
        return cls((), mapping.items)


@dataclass(frozen=True, slots=True)
class _Slice:
    parts: tuple[str, ...]

    def __str__(self):
        return ":".join(self.parts)


@dataclass(frozen=True, slots=True)
class _Iterator:
    source: str


@dataclass(frozen=True, slots=True)
class _Augment:
    left: str
    operator: str
    right: str


def _parameters(
    code: types.CodeType,
    defaults: tuple[str, ...] = (),
    kwdefaults: tuple[tuple[str, str], ...] = (),
    annotations: tuple[tuple[str, str], ...] = (),
) -> str:
    if code.co_flags & inspect.CO_ITERABLE_COROUTINE:
        raise DecompilationError(
            "Generator/coroutine reconstruction is not implemented"
        )
    names = code.co_varnames
    annotation_map = dict(annotations)

    def parameter(name):
        return name + ": " + annotation_map[name] if name in annotation_map else name

    positional = [parameter(name) for name in names[: code.co_argcount]]
    default_start = len(positional) - len(defaults)
    if default_start < 0:
        raise DecompilationError("Too many positional defaults")
    for index, expression in enumerate(defaults, default_start):
        positional[index] += "=" + expression
    if code.co_posonlyargcount:
        positional.insert(code.co_posonlyargcount, "/")
    kwonly = list(names[code.co_argcount : code.co_argcount + code.co_kwonlyargcount])
    keyword_defaults = dict(kwdefaults)
    if len(keyword_defaults) != len(kwdefaults) or not keyword_defaults.keys() <= set(
        kwonly
    ):
        raise DecompilationError("Invalid keyword-only defaults")
    kwonly = [
        parameter(name) + "=" + keyword_defaults[name]
        if name in keyword_defaults
        else parameter(name)
        for name in kwonly
    ]
    extra = code.co_argcount + code.co_kwonlyargcount
    if code.co_flags & inspect.CO_VARARGS:
        positional.append("*" + parameter(names[extra]))
        extra += 1
    elif kwonly:
        positional.append("*")
    positional.extend(kwonly)
    if code.co_flags & inspect.CO_VARKEYWORDS:
        positional.append("**" + parameter(names[extra]))
    return ", ".join(positional)


def translate(code: types.CodeType) -> str:
    """Recover supported module statements; never invent missing semantics."""
    if code.co_name != "<module>":
        raise DecompilationError("Expected a module code object")
    source = _translate(code, module=True)
    return (
        align_class_lines(source, code) if sys.version_info[:2] >= (3, 13) else source
    )


def _translate(
    code: types.CodeType,
    *,
    module: bool,
    class_body: bool = False,
    lexical_class: str | None = None,
) -> str:
    if module and (code.co_freevars or code.co_cellvars):
        raise DecompilationError("Module code cannot own closure variables")
    decoded = decode_native(code)
    instructions = decoded.instructions
    from pydecall.backends.constant_origins import annotate_integer_origins

    instructions = annotate_integer_origins(code, instructions)
    entries = decoded.exception_entries
    if entries and sys.version_info[:3] == (3, 15, 0):
        from pydecall.backends.exception_common import coalesce_not_taken_gaps

        entries = coalesce_not_taken_gaps(instructions, entries)
    if code.co_flags & inspect.CO_ASYNC_GENERATOR:
        from pydecall.backends.generator_regions import (
            prepare_async_generator,
            project_async_generator_yields,
        )

        if any(item.opname == "GET_AWAITABLE" for item in instructions) or (
            entries
            and any(
                entry.depth != 0
                or not entry.lasti
                or entry.target != instructions[-2].offset
                for entry in entries
            )
        ):
            from pydecall.backends.coroutine_regions import prepare_coroutine

            instructions, entries = prepare_coroutine(
                instructions, entries, frame_kind="async_generator"
            )
            instructions = project_async_generator_yields(instructions)
        else:
            instructions = prepare_async_generator(instructions, entries)
            entries = ()
    elif code.co_flags & inspect.CO_GENERATOR:
        from pydecall.backends.generator_regions import prepare_generator

        if entries and any(
            entry.depth != 0
            or not entry.lasti
            or entry.target != instructions[-2].offset
            for entry in entries
        ):
            from pydecall.backends.coroutine_regions import prepare_coroutine

            instructions, entries = prepare_coroutine(
                instructions, entries, frame_kind="generator"
            )
        else:
            instructions = prepare_generator(instructions, entries)
            entries = ()
    elif code.co_flags & inspect.CO_COROUTINE:
        from pydecall.backends.coroutine_regions import prepare_coroutine

        instructions, entries = prepare_coroutine(instructions, entries)
    if class_body:
        instructions = class_body_instructions(code, instructions)
    offsets = {
        instruction.offset: index for index, instruction in enumerate(instructions)
    }
    if entries:

        def render(items, start, end, *, expression=False, tail_return=False):
            return _render(
                items,
                offsets,
                start,
                end,
                module=module or class_body,
                expression_only=expression,
                tail_return=tail_return,
                private_class=code.co_name if class_body else lexical_class,
            )

        lines = render_exception_region(instructions, entries, render)
    else:
        lines = _render(
            instructions,
            offsets,
            0,
            len(instructions),
            module=module or class_body,
            private_class=code.co_name if class_body else lexical_class,
            preserve_leading_nop=not module
            and not class_body
            and not code.co_flags
            & (
                inspect.CO_GENERATOR | inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR
            ),
        )
    if not module:
        if (
            code.co_flags & inspect.CO_GENERATOR
            and not any(
                i.opname in {"YIELD_VALUE", "SOURCE_YIELD_FROM", "YIELD_FROM"}
                for i in instructions
            )
            and lines
            and lines[-1].startswith("return")
        ):
            used_constants = {i.arg for i in instructions if i.opname == "LOAD_CONST"}
            retained_false = any(
                value is False and type(value) is bool and index not in used_constants
                for index, value in enumerate(code.co_consts)
            )
            if retained_false and lines == ["return None"]:
                lines = ["while False:\n    yield"]
            else:
                lines.append("yield")
        nonlocals = sorted(
            {
                item.argval
                for item in instructions
                if item.opname in {"STORE_DEREF", "DELETE_DEREF"}
                and item.argval in code.co_freevars
            }
        )
        if nonlocals:
            lines.insert(0, "nonlocal " + ", ".join(nonlocals))
    globals_ = sorted(
        {
            item.argval
            for item in instructions
            if item.opname in {"STORE_GLOBAL", "DELETE_GLOBAL"}
        }
    )
    if globals_:
        lines.insert(0, "global " + ", ".join(globals_))
    if (
        not module
        and not class_body
        and code.co_consts
        and isinstance(code.co_consts[0], str)
        and (sys.version_info[:2] < (3, 14) or code.co_flags & inspect.CO_HAS_DOCSTRING)
    ):
        lines.insert(0, repr(code.co_consts[0]))
    return "\n".join(lines) + "\n" if lines else "pass\n"


def _block(lines: list[str]) -> str:
    return textwrap.indent("\n".join(lines) if lines else "pass", "    ")


def _render(
    instructions,
    offsets,
    start: int,
    end: int,
    *,
    module: bool,
    loop_head: int | None = None,
    loop_breaks: dict[int, int] | None = None,
    expression_only: bool = False,
    tail_return: bool = False,
    private_class: str | None = None,
    preserve_leading_nop: bool = False,
) -> list[str]:
    """Render forward, stack-balanced regions; refuse unstructured edges."""
    stack: list = []
    lines: list[str] = []
    index = start
    expression_start = start
    raising_region = False
    keyword_names = None
    loop_heads = {
        item.jump_target
        for item in instructions[start:end]
        if item.opname == "JUMP_BACKWARD"
    }
    while index < end:
        if not stack:
            expression_start = index
        instruction = instructions[index]
        index += 1
        op = instruction.opname
        value = instruction.argval
        if (
            not stack
            and not expression_only
            and (op in {"NOP", "RESUME"} or instruction.offset in loop_heads)
        ):
            from pydecall.backends.loop_regions import (
                infinite_loop_region,
                infinite_return_breaks,
            )

            constant_loop = infinite_loop_region(instructions, index - 1, end)
            if constant_loop is not None and constant_loop[3] != loop_head:
                begin, finish, exit_index, head = constant_loop
                try:
                    breaks, join = while_break_regions(
                        instructions,
                        offsets,
                        begin,
                        finish,
                        exit_index,
                        end,
                        conditional=True,
                    )
                    continuation = []
                    if exit_index == end and not breaks:
                        returns = infinite_return_breaks(instructions, begin, finish)
                        if returns is not None:
                            breaks, tail_begin, tail_end = returns
                            continuation = _render(
                                instructions,
                                offsets,
                                tail_begin,
                                tail_end,
                                module=module,
                                private_class=private_class,
                            )
                    body = _render(
                        while_condition_view(instructions, begin, finish, head, head),
                        offsets,
                        begin,
                        finish,
                        module=module,
                        private_class=private_class,
                        loop_head=head,
                        loop_breaks=breaks,
                    )
                except (DecompilationError, IndexError):
                    pass
                else:
                    lines.append("while True:\n" + _block(body))
                    lines.extend(continuation)
                    index = join
                    continue
            # Folded multi-line defaults can retain a real statement NOP.
            # Projected class scaffolding keeps its original opcode and must
            # not acquire an extra pass here.
            if op == "NOP" and (
                (preserve_leading_nop and not lines)
                or (
                    instruction.opcode == dis.opmap["NOP"]
                    and index < end
                    and instructions[index].opname == "LOAD_CONST"
                    and type(instructions[index].argval) is tuple
                )
            ):
                lines.append("pass")
        if raising_region and op not in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}:
            raise DecompilationError("Raising region has an unmodeled continuation")
        if any(value is _RETURN_REGION for value in stack) and op not in {
            "NOP",
            "NOT_TAKEN",
            "PRECALL",
            "EXTENDED_ARG",
        }:
            raise DecompilationError(
                "Pending region return has an unmodeled continuation"
            )
        if op == "SOURCE_YIELD_FROM":
            if not stack:
                raise DecompilationError("Delegated yield operand stack is empty")
            stack.append(f"(yield from {stack.pop()})")
            continue
        if op == "SOURCE_AWAIT":
            if value not in {None, 0}:
                raise DecompilationError("Context await outside its entry/exit region")
            if not stack:
                raise DecompilationError("Await operand stack is empty")
            stack.append(f"(await {stack.pop()})")
            continue
        if op in {"SOURCE_WITH", "SOURCE_ASYNC_WITH"}:
            if len(stack) != 1:
                raise DecompilationError("Context manager expression stack differs")
            manager = stack.pop()
            alias, body = value
            binding = " as " + alias if alias else ""
            keyword = "async with" if op == "SOURCE_ASYNC_WITH" else "with"
            lines.append(f"{keyword} {manager}{binding}:\n" + _block(body))
            continue
        if op == "SOURCE_INLINE_COMPREHENSION":
            from pydecall.backends.comprehension_clauses import comprehension_source

            iterable = stack.pop()
            if isinstance(iterable, _Iterator):
                iterable = iterable.source
            kind, clauses, element = value
            stack.append(comprehension_source(kind, clauses, element, iterable))
            continue
        if op in {"SOURCE_BLOCK", "RETURN_BLOCK", "RAISE_BLOCK"}:
            if (
                stack
                or not isinstance(value, tuple)
                or not all(isinstance(line, str) for line in value)
            ):
                raise DecompilationError("Invalid opaque statement region")
            lines.extend(value)
            if op == "RETURN_BLOCK":
                stack.append(_RETURN_REGION)
            if op == "RAISE_BLOCK":
                raising_region = True
            continue
        if loop_breaks and index - 1 in loop_breaks and not op.startswith("POP_JUMP"):
            resume = loop_breaks[index - 1]
            if stack or resume > end:
                raise DecompilationError(
                    "Break epilogue crosses its stack-balanced region"
                )
            if instruction.opname != "REGION_BREAK_EXIT":
                lines.append("break")
            index = resume
            continue
        if op in {
            "RESUME",
            "CACHE",
            "NOP",
            "EXTENDED_ARG",
            "MAKE_CELL",
            "COPY_FREE_VARS",
            "PRECALL",
            "TO_BOOL",
            "NOT_TAKEN",
        }:
            continue
        if (
            op
            in {
                "STORE_FAST",
                "STORE_NAME",
                "STORE_GLOBAL",
                "STORE_DEREF",
                "STORE_FAST_STORE_FAST",
                "STORE_FAST_LOAD_FAST",
            }
            and len(stack) >= 2
            and all(isinstance(value, (str, _Tuple, _Mapping)) for value in stack)
        ):
            from pydecall.backends.assignment_regions import parallel_assignment

            assignment = parallel_assignment(instructions, index - 1, end, len(stack))
            if assignment is not None:
                names, index, instructions = assignment
                values = ", ".join(str(value) for value in stack)
                lines.append("(" + ", ".join(names) + ") = (" + values + ")")
                stack.clear()
                continue
        if op in {"SETUP_WITH", "BEFORE_ASYNC_WITH"}:
            if len(stack) != 1:
                raise DecompilationError(
                    "Block context manager expression stack differs"
                )
            from pydecall.backends.legacy_with_blocks import render_block_with

            alias, body, asynchronous, continuation, index = render_block_with(
                instructions,
                index - 1,
                end,
                lambda items, begin, finish, tail_return=False: _render(
                    items,
                    offsets,
                    begin,
                    finish,
                    module=module,
                    private_class=private_class,
                    tail_return=tail_return,
                    loop_head=loop_head,
                    loop_breaks=loop_breaks,
                ),
            )
            manager = stack.pop()
            binding = " as " + alias if alias else ""
            keyword = "async with" if asynchronous else "with"
            lines.append(f"{keyword} {manager}{binding}:\n" + _block(body))
            lines.extend(continuation)
        elif op in {"SETUP_FINALLY", "SETUP_EXCEPT"}:
            if stack:
                raise DecompilationError(
                    "Historical protected block has a live expression stack"
                )
            from pydecall.backends.block_regions import render_setup

            region, index = render_setup(
                instructions,
                index - 1,
                end,
                lambda items, begin, finish, expression=False: _render(
                    items,
                    offsets,
                    begin,
                    finish,
                    module=module,
                    private_class=private_class,
                    expression_only=expression,
                ),
            )
            lines.extend(region)
        elif op == "IMPORT_NAME":
            from pydecall.backends.import_regions import render_import

            imported = stack.pop()
            level = ast.literal_eval(str(stack.pop()))
            fromlist = (
                imported.constants
                if isinstance(imported, _Tuple)
                else ast.literal_eval(str(imported))
            )
            statement, index = render_import(
                instructions, index - 1, end, level, fromlist
            )
            lines.append(statement)
        elif op in {"SWAP", "ROT_TWO"} or (
            op == "COPY"
            and instruction.arg == 1
            and index < end
            and instructions[index].opname == "ROT_THREE"
        ):
            if (
                op in {"SWAP", "ROT_TWO"}
                and len(stack) == 2
                and (op == "ROT_TWO" or instruction.arg == 2)
            ):
                from pydecall.backends.assignment_regions import subscript_pair

                pair = subscript_pair(
                    instructions,
                    index,
                    end,
                    lambda items, begin, finish: _render(
                        items,
                        offsets,
                        begin,
                        finish,
                        module=module,
                        private_class=private_class,
                        expression_only=True,
                    )[0],
                )
                if pair is not None:
                    targets, index = pair
                    left, right = stack
                    stack.clear()
                    lines.append(f"{targets[0]}, {targets[1]} = {left}, {right}")
                    continue
            # A for-body is rendered without its live iterator. CPython removes
            # that iterator beneath a returned value with SWAP/POP_TOP.
            if len(stack) == 1 and op in {"SWAP", "ROT_TWO"}:
                from pydecall.backends.loop_regions import iterator_return_cleanup

                returned = iterator_return_cleanup(instructions, index - 1, end)
                if returned is not None:
                    index = returned
                    continue
            from pydecall.backends.comparison_regions import chained_statement

            if len(stack) < 2:
                raise DecompilationError("Chained comparison stack underflow")
            instructions, index, operators, operands = chained_statement(
                instructions,
                offsets,
                index - 1,
                end,
                lambda begin, finish, items=instructions: _render(
                    items,
                    offsets,
                    begin,
                    finish,
                    module=module,
                    private_class=private_class,
                    expression_only=True,
                )[0],
            )
            middle, left = stack.pop(), stack.pop()
            chain = f"{left} {operators[0]} {middle}"
            suffix = "".join(
                f" {operator} {operand}"
                for operator, operand in zip(operators[1:], operands, strict=True)
            )
            stack.append(f"({chain}{suffix})")
        elif op == "COPY":
            if sys.version_info[:2] >= (3, 14) and stack:
                from pydecall.backends.builtin_generators import (
                    guarded_generator_fallback,
                )

                fallback = guarded_generator_fallback(instructions, index - 1, end)
                if fallback is not None:
                    index = fallback
                    continue
            from pydecall.backends.attribute_assignments import attribute_augment

            augmented = attribute_augment(
                instructions,
                index - 1,
                end,
                lambda begin, finish, items=instructions: _render(
                    items,
                    offsets,
                    begin,
                    finish,
                    module=module,
                    private_class=private_class,
                    expression_only=True,
                )[0],
            )
            if augmented is not None:
                if len(stack) != 1:
                    raise DecompilationError("Augmented attribute owner stack differs")
                name, operator, right, index = augmented
                prefix = "_" + private_class.lstrip("_") if private_class else ""
                if (
                    prefix
                    and name.startswith(prefix + "__")
                    and not name.endswith("__")
                ):
                    name = name[len(prefix) :]
                lines.append(f"({stack.pop()}).{name} {operator} {right}")
                continue
            from pydecall.backends.assignment_regions import (
                assignment_chain,
                attribute_assignment_chain,
            )

            chain = attribute_assignment_chain(
                instructions, index - 1, end, private_class
            ) or assignment_chain(instructions, index - 1, end)
            if chain is not None:
                if instruction.arg != 1 or len(stack) != 1:
                    raise DecompilationError("Assignment chain stack not balanced")
                names, index = chain
                lines.append(" = ".join(names) + " = " + str(stack.pop()))
                continue
            if (
                instruction.arg == 1
                and stack
                and index < end
                and instructions[index].opname == "STORE_FAST_LOAD_FAST"
            ):
                names = instructions[index].argval
                if (
                    not isinstance(names, tuple)
                    or len(names) != 2
                    or any(
                        type(name) is not str or not name.isidentifier()
                        for name in names
                    )
                ):
                    raise DecompilationError("Fused named-expression binding differs")
                target_name, following_load = names
                stack.append(f"({target_name} := {stack.pop()})")
                stack.append(following_load)
                index += 1
                continue
            if (
                instruction.arg == 1
                and stack
                and index < end
                and instructions[index].opname
                in {"STORE_FAST", "STORE_NAME", "STORE_GLOBAL", "STORE_DEREF"}
                and type(instructions[index].argval) is str
                and instructions[index].argval.isidentifier()
            ):
                target_name = instructions[index].argval
                stack.append(f"({target_name} := {stack.pop()})")
                index += 1
                continue
            from pydecall.backends.expression_regions import (
                shared_short_circuit,
                short_circuit_region,
            )

            if instruction.arg != 1 or not stack:
                raise DecompilationError("Unmodeled expression stack copy")
            right_start, target, operator = short_circuit_region(
                instructions, offsets, index - 1, end
            )
            shared = shared_short_circuit(
                instructions, offsets, right_start, target, end
            )
            if shared is not None:
                middle_end, last_start, join, outer_operator = shared
                if operator == outer_operator:
                    raise DecompilationError(
                        "Unexpected shared boolean branch polarity"
                    )
                middle = _render(
                    instructions,
                    offsets,
                    right_start,
                    middle_end,
                    module=module,
                    private_class=private_class,
                    expression_only=True,
                )[0]
                last = _render(
                    instructions,
                    offsets,
                    last_start,
                    join,
                    module=module,
                    private_class=private_class,
                    expression_only=True,
                )[0]
                left = stack.pop()
                stack.append(f"(({left} {operator} {middle}) {outer_operator} {last})")
                index = join
                continue
            right = _render(
                instructions,
                offsets,
                right_start,
                target,
                module=module,
                private_class=private_class,
                expression_only=True,
            )[0]
            left = stack.pop()
            stack.append(f"({left} {operator} {right})")
            index = target
        elif op in {"LOAD_CONST", "LOAD_SMALL_INT", "LOAD_COMMON_CONSTANT"}:
            if value is Ellipsis:
                stack.append("...")
                continue
            if type(value) is frozenset:
                constant_key(value)
                stack.append(_Set(tuple(sorted(repr(item) for item in value))))
                continue
            if type(value) is int and instruction.argrepr.startswith(
                "SOURCE_FOLDED_INT:"
            ):
                stack.append(instruction.argrepr[len("SOURCE_FOLDED_INT:") :])
                continue
            if type(value) is slice:
                constant_key(value)
                parts = (
                    (value.start, value.stop)
                    if value.step is None
                    else (value.start, value.stop, value.step)
                )
                stack.append(_Slice(tuple(repr(item) for item in parts)))
                continue
            if isinstance(value, types.CodeType):
                stack.append(value)
                continue
            if type(value) is tuple:
                constant_key(value)
                stack.append(_Tuple(tuple(repr(item) for item in value), value))
                continue
            if type(value) not in {str, bytes, int, float, complex, bool, type(None)}:
                raise DecompilationError("Unsupported constant type")
            stack.append(repr(value))
        elif op in {"BUILD_TUPLE", "BUILD_LIST", "BUILD_SET"}:
            values = tuple(stack.pop() for _ in range(instruction.arg))[::-1]
            if (
                sys.version_info[:2] >= (3, 13)
                and op == "BUILD_TUPLE"
                and index + 2 < end
                and instructions[index].opname == "LOAD_CONST"
                and isinstance(instructions[index].argval, types.CodeType)
                and values == instructions[index].argval.co_freevars
                and instructions[index + 1].opname == "MAKE_FUNCTION"
                and instructions[index + 2].opname == "SET_FUNCTION_ATTRIBUTE"
                and instructions[index + 2].arg == 8
            ):
                stack.append(_Closure(values))
                continue
            if (
                op == "BUILD_TUPLE"
                and values
                and all(isinstance(item, _Cell) for item in values)
            ):
                stack.append(_Closure(tuple(item.name for item in values)))
                continue
            items = tuple(str(item) for item in values)
            if op == "BUILD_SET":
                stack.append(_Set(items))
            elif op == "BUILD_TUPLE":
                from pydecall.backends.sequence_regions import tuple_load_breaks

                stack.append(
                    _Tuple(
                        items,
                        breaks=tuple_load_breaks(instructions, index - 1, items)
                        if instruction.source_line is not None
                        else frozenset(),
                    )
                )
            else:
                from pydecall.backends.sequence_regions import (
                    ListBuilder,
                    tuple_load_breaks,
                )

                stack.append(
                    ListBuilder(
                        items, breaks=tuple_load_breaks(instructions, index - 1, items)
                    )
                )
        elif op == "BUILD_SET_UNPACK":
            if type(instruction.arg) is not int or not 1 <= instruction.arg <= len(
                stack
            ):
                raise DecompilationError("Invalid historical set expansion count")
            pieces = [stack.pop() for _ in range(instruction.arg)][::-1]
            stack.append(
                _Set(
                    tuple(
                        part
                        for piece in pieces
                        for part in (
                            piece.items
                            if isinstance(piece, _Set)
                            else ("*" + str(piece),)
                        )
                    )
                )
            )
        elif op == "BUILD_CONST_KEY_MAP":
            keys = stack.pop()
            if (
                not isinstance(keys, _Tuple)
                or keys.constants is None
                or len(keys.constants) != instruction.arg
            ):
                raise DecompilationError("Constant map requires literal string keys")
            values = tuple(str(stack.pop()) for _ in range(instruction.arg))[::-1]
            separate_loads = (
                sys.version_info[:2] >= (3, 13)
                and len(values) >= 2
                and index >= 4
                and all(
                    item.opname in {"LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_FAST_CHECK"}
                    for item in instructions[index - 4 : index - 2]
                )
            )
            stack.append(
                _Mapping(
                    tuple(
                        zip(
                            (
                                key if type(key) is str else _ExpressionKey(repr(key))
                                for key in keys.constants
                            ),
                            values,
                            strict=True,
                        )
                    ),
                    separate_loads,
                )
            )
        elif op == "BUILD_MAP":
            pairs = []
            for _ in range(instruction.arg):
                expression, key_expression = str(stack.pop()), str(stack.pop())
                try:
                    key = ast.literal_eval(key_expression)
                except (ValueError, SyntaxError):
                    key = _ExpressionKey(key_expression)
                if type(key) is not str:
                    key = _ExpressionKey(key_expression)
                pairs.append((key, expression))
            stack.append(_Mapping(tuple(reversed(pairs))))
        elif op in {
            "LOAD_NAME",
            "LOAD_FAST",
            "LOAD_FAST_CHECK",
            "LOAD_FAST_BORROW",
            "LOAD_GLOBAL",
            "LOAD_DEREF",
        }:
            null_call = (
                op == "LOAD_GLOBAL"
                and sys.version_info[:2] >= (3, 11)
                and instruction.arg & 1
            )
            if null_call and sys.version_info[:2] <= (3, 12):
                stack.append(None)  # NULL call sentinel, not Python None.
            stack.append(str(value))
            if null_call and sys.version_info[:2] >= (3, 13):
                stack.append(None)
        elif op in {"LOAD_FAST_LOAD_FAST", "LOAD_FAST_BORROW_LOAD_FAST_BORROW"}:
            stack.extend(value)
        elif op == "LOAD_CLOSURE":
            stack.append(_Cell(str(value)))
        elif op == "LOAD_BUILD_CLASS":
            stack.append(_BUILD_CLASS)
        elif op in {"LOAD_ATTR", "LOAD_METHOD"}:
            prefix = "_" + private_class.lstrip("_") if private_class else ""
            if prefix and value.startswith(prefix + "__") and not value.endswith("__"):
                value = value[len(prefix) :]
            attribute = f"({stack.pop()}).{value}"
            if (
                op == "LOAD_METHOD"
                or sys.version_info[:2] >= (3, 12)
                and instruction.arg & 1
            ):
                if sys.version_info[:2] >= (3, 13):
                    stack.extend((attribute, None))
                else:
                    stack.extend((None, attribute))
            else:
                stack.append(attribute)
        elif op == "LOAD_SUPER_ATTR":
            receiver, owner, function = stack.pop(), stack.pop(), stack.pop()
            if function != "super":
                raise DecompilationError(
                    "Super attribute requires the compiler's super name"
                )
            if instruction.arg & 2:
                arguments = f"{owner}, {receiver}"
            elif owner == "__class__":
                arguments = ""
            else:
                raise DecompilationError("Implicit super class cell does not match")
            attribute = f"(super({arguments})).{value}"
            if instruction.arg & 1:
                stack.extend(
                    (attribute, None)
                    if sys.version_info[:2] >= (3, 13)
                    else (None, attribute)
                )
            else:
                stack.append(attribute)
        elif op == "STORE_ATTR":
            prefix = "_" + private_class.lstrip("_") if private_class else ""
            if prefix and value.startswith(prefix + "__") and not value.endswith("__"):
                value = value[len(prefix) :]
            owner, expression = stack.pop(), stack.pop()
            lines.append(f"({owner}).{value} = {expression}")
        elif op == "PUSH_NULL":
            stack.append(None)
        elif op == "GET_ITER":
            stack.append(_Iterator(stack.pop()))
        elif op == "FOR_ITER":
            header = offsets[instruction.offset]
            while header > 0 and instructions[header - 1].opname == "EXTENDED_ARG":
                header -= 1
            header_offset = instructions[header].offset
            iterator = stack.pop()
            if not isinstance(iterator, _Iterator) or stack:
                raise DecompilationError("Unsupported iterator stack layout")
            stop = offsets.get(instruction.jump_target)
            if stop is None or not (
                index < stop < end
                or sys.version_info[:2] < (3, 12)
                and index < stop == end
            ):
                raise DecompilationError("For-loop exit escapes the region")
            if (
                sys.version_info[:2] >= (3, 12)
                and instructions[stop].opname != "END_FOR"
            ):
                raise DecompilationError("Noncanonical for-loop/break layout")
            from pydecall.backends.loop_bindings import loop_binding

            view, body_start, target_name = loop_binding(
                instructions, index, stop, private_class=private_class
            )
            breaks, join = for_break_regions(
                view,
                offsets,
                body_start,
                stop,
                end,
                outer_loop_head=loop_head,
            )
            body_end = stop
            if (
                sys.version_info[:2] < (3, 12)
                and not breaks
                and view[stop - 1].opname == "JUMP_BACKWARD"
                and view[stop - 1].jump_target == header_offset
            ):
                body_end -= 1
            body = _render(
                view,
                offsets,
                body_start,
                body_end,
                module=module,
                private_class=private_class,
                loop_head=header_offset,
                loop_breaks=breaks,
            )
            lines.append(f"for {target_name} in {iterator.source}:\n" + _block(body))
            normal_exit = normal_for_exit(instructions, stop, end)
            if join > normal_exit:
                otherwise = _render(
                    instructions,
                    offsets,
                    normal_exit,
                    join,
                    module=module,
                    private_class=private_class,
                    loop_head=loop_head,
                    loop_breaks=loop_breaks,
                )
                lines.append("else:\n" + _block(otherwise))
            index = join
        elif op == "CALL_FUNCTION_EX":
            if instruction.arg not in {0, 1, None}:
                raise DecompilationError("Invalid star-call flags")
            keywords = (
                stack.pop()
                if sys.version_info[:2] >= (3, 14) or instruction.arg
                else None
            )
            arguments = stack.pop()
            if sys.version_info[:2] >= (3, 13):
                sentinel, function = stack.pop(), stack.pop()
            elif sys.version_info[:2] < (3, 11):
                function, sentinel = stack.pop(), None
            else:
                function, sentinel = stack.pop(), stack.pop()
            if sentinel is not None or function is _BUILD_CLASS:
                raise DecompilationError("Implicit star-call binding not modeled")
            if keywords is not None and not isinstance(keywords, _KeywordExpansion):
                if isinstance(keywords, _Mapping):
                    keywords = _KeywordExpansion.from_mapping(keywords)
                elif sys.version_info[:2] < (3, 9):
                    keywords = _KeywordExpansion((str(keywords),))
                else:
                    raise DecompilationError("Unmodeled star keyword expansion")
            suffix = (
                "".join(", " + name + "=" + source for name, source in keywords.prefix)
                + "".join(", **" + source for source in keywords.sources)
                if keywords is not None
                else ""
            )
            stack.append(f"{function}(*{arguments}{suffix})")
        elif op == "BUILD_MAP_UNPACK_WITH_CALL":
            if sys.version_info[:2] >= (3, 9) or not 1 <= instruction.arg <= len(stack):
                raise DecompilationError("Invalid historical call mapping count")
            mappings = [stack.pop() for _ in range(instruction.arg)][::-1]
            prefix = ()
            if isinstance(mappings[0], _Mapping):
                prefix = _KeywordExpansion.from_mapping(mappings.pop(0)).prefix
            stack.append(_KeywordExpansion(tuple(str(x) for x in mappings), prefix))
        elif op == "DICT_MERGE":
            update, mapping = stack.pop(), stack.pop()
            if instruction.arg != 1:
                raise DecompilationError("Unsupported keyword merge depth")
            if isinstance(mapping, _Mapping) and not mapping.items:
                sources = ()
                prefix = ()
            elif isinstance(mapping, _KeywordExpansion):
                sources = mapping.sources
                prefix = mapping.prefix
            elif isinstance(mapping, _Mapping):
                prefix = _KeywordExpansion.from_mapping(mapping).prefix
                sources = ()
            else:
                raise DecompilationError("Keyword merge prefix not modeled")
            stack.append(_KeywordExpansion(sources + (str(update),), prefix))
        elif op == "KW_NAMES":
            if keyword_names is not None or type(value) is not tuple:
                raise DecompilationError("Invalid keyword-call metadata")
            keyword_names = value
        elif op in {
            "CALL",
            "CALL_KW",
            "CALL_FUNCTION",
            "CALL_FUNCTION_KW",
            "CALL_METHOD",
        }:
            if op in {"CALL_KW", "CALL_FUNCTION_KW"}:
                names = stack.pop()
                if not isinstance(names, _Tuple) or names.constants is None:
                    raise DecompilationError("Keyword names must be a constant tuple")
                keyword_names = names.constants
            count = instruction.arg
            if keyword_names is not None and (
                len(keyword_names) > count
                or len(set(keyword_names)) != len(keyword_names)
                or any(
                    type(name) is not str or not name.isidentifier()
                    for name in keyword_names
                )
            ):
                raise DecompilationError("Invalid keyword argument names")
            arguments = [stack.pop() for _ in range(count)][::-1]
            if op in {"CALL_FUNCTION", "CALL_FUNCTION_KW"}:
                function = stack.pop()
                sentinel = None
                if (
                    keyword_names is None
                    and count == 1
                    and isinstance(function, _Function)
                    and function.code.co_name
                    in {"<genexpr>", "<listcomp>", "<setcomp>", "<dictcomp>"}
                    and isinstance(arguments[0], _Iterator)
                    and not function.defaults
                    and not function.kwdefaults
                    and not function.decorators
                ):
                    from pydecall.backends.generator_expressions import (
                        render_generator_expression,
                    )
                    from pydecall.backends.legacy_comprehensions import (
                        render_legacy_comprehension,
                    )

                    renderer = (
                        render_generator_expression
                        if function.code.co_name == "<genexpr>"
                        else render_legacy_comprehension
                    )

                    stack.append(
                        renderer(
                            function.code,
                            arguments[0].source,
                            _render,
                            private_class=private_class,
                        )
                    )
                    continue
                if (
                    isinstance(function, str)
                    and count == 1
                    and isinstance(arguments[0], _Function)
                    and arguments[0].code.co_name != "<lambda>"
                ):
                    stack.append(
                        replace(
                            arguments[0],
                            decorators=(function,) + arguments[0].decorators,
                        )
                    )
                    keyword_names = None
                    continue
            elif sys.version_info[:2] >= (3, 13):
                sentinel = stack.pop()
                function = stack.pop()
            else:
                function = stack.pop()
                sentinel = stack.pop() if stack else "missing"
            if sentinel is not None:
                from pydecall.backends.formatted_strings import FormattedString
                from pydecall.backends.sequence_regions import ListBuilder

                generator = function if isinstance(function, _Function) else sentinel
                argument = sentinel if isinstance(function, _Function) else function
                if (
                    count == 0
                    and keyword_names is None
                    and isinstance(generator, _Function)
                    and generator.code.co_name
                    in {"<genexpr>", "<listcomp>", "<setcomp>", "<dictcomp>"}
                    and (
                        isinstance(argument, _Iterator)
                        or (
                            sys.version_info[:2] >= (3, 15)
                            or sys.version_info[:3] == (3, 13, 4)
                        )
                        and isinstance(
                            argument,
                            (str, _Tuple, _Mapping, _Set, ListBuilder, FormattedString),
                        )
                    )
                    and not generator.defaults
                    and not generator.kwdefaults
                    and not generator.decorators
                ):
                    from pydecall.backends.generator_expressions import (
                        render_generator_expression,
                    )
                    from pydecall.backends.legacy_comprehensions import (
                        render_legacy_comprehension,
                    )

                    renderer = (
                        render_generator_expression
                        if generator.code.co_name == "<genexpr>"
                        else render_legacy_comprehension
                    )

                    stack.append(
                        renderer(
                            generator.code,
                            argument.source
                            if isinstance(argument, _Iterator)
                            else argument,
                            _render,
                            private_class=private_class,
                        )
                    )
                    continue
                decorated = function if isinstance(function, _Function) else sentinel
                decorator = sentinel if isinstance(function, _Function) else function
                if (
                    count == 0
                    and keyword_names is None
                    and isinstance(decorated, _Function)
                    and isinstance(decorator, str)
                ):
                    stack.append(
                        replace(
                            decorated, decorators=(decorator,) + decorated.decorators
                        )
                    )
                    continue
                raise DecompilationError("Unsupported method/implicit-argument call")
            if function is _BUILD_CLASS:
                positional = len(arguments) - len(keyword_names or ())
                if (
                    positional < 2
                    or not isinstance(arguments[0], _Function)
                    or arguments[1] != repr(arguments[0].code.co_name)
                    or arguments[0].defaults
                    or arguments[0].kwdefaults
                ):
                    raise DecompilationError("Unsupported class builder arguments")
                stack.append(
                    _Class(
                        arguments[0].code,
                        tuple(str(arg) for arg in arguments[2:positional]),
                        tuple(
                            zip(
                                keyword_names or (),
                                map(str, arguments[positional:]),
                                strict=True,
                            )
                        ),
                    )
                )
            else:
                args = [str(arg) for arg in arguments]
                breaks = frozenset()
                if op == "CALL_KW" and keyword_names:
                    from pydecall.backends.sequence_regions import (
                        call_load_breaks,
                        tuple_load_breaks,
                    )

                    breaks = call_load_breaks(instructions, index - 2, tuple(args))
                    if not breaks:
                        # Retain the older exact keyword suffix path when a
                        # complex positional expression is outside the new leaf.
                        begin = len(args) - len(keyword_names)
                        breaks = frozenset(
                            begin + i
                            for i in tuple_load_breaks(
                                instructions, index - 2, tuple(args[begin:])
                            )
                        )
                if keyword_names:
                    begin = len(args) - len(keyword_names)
                    for position, name in enumerate(keyword_names, begin):
                        args[position] = name + "=" + args[position]
                joined = ", ".join(
                    ("\n" if position in breaks else "") + arg
                    for position, arg in enumerate(args)
                )
                stack.append(f"{function}({joined})")
            keyword_names = None
        elif op == "MAP_ADD":
            item, key = stack.pop(), stack.pop()
            if instruction.arg != 1 or not stack or not isinstance(stack[-1], _Mapping):
                raise DecompilationError("Nonliteral MAP_ADD region not modeled")
            mapping = stack.pop()
            try:
                literal_key = ast.literal_eval(str(key))
            except (ValueError, SyntaxError):
                literal_key = _ExpressionKey(str(key))
            if type(literal_key) is not str:
                literal_key = _ExpressionKey(str(key))
            stack.append(_Mapping(mapping.items + ((literal_key, str(item)),)))
        elif op in {"SET_UPDATE", "SET_ADD"}:
            update = stack.pop()
            if instruction.arg != 1 or not stack or not isinstance(stack[-1], _Set):
                raise DecompilationError("Set update depth is not modeled")
            original = stack.pop()
            items = (
                update.items
                if op == "SET_UPDATE" and isinstance(update, _Set)
                else (("*" if op == "SET_UPDATE" else "") + str(update),)
            )
            stack.append(_Set(original.items + items))
        elif op == "DICT_UPDATE":
            update = stack.pop()
            if instruction.arg != 1 or not stack or not isinstance(stack[-1], _Mapping):
                raise DecompilationError("Nonliteral dictionary update not modeled")
            mapping = stack.pop()
            has_unpack = any(isinstance(key, _UnpackKey) for key, _ in mapping.items)
            if isinstance(update, _Mapping) and (
                has_unpack or len(mapping.items) >= 17
            ):
                stack.append(_Mapping(mapping.items + update.items))
            else:
                stack.append(_Mapping(mapping.items + ((_UnpackKey(), str(update)),)))
        elif op in {
            "FORMAT_VALUE",
            "CONVERT_VALUE",
            "FORMAT_SIMPLE",
            "FORMAT_WITH_SPEC",
            "BUILD_STRING",
        }:
            from pydecall.backends.formatted_strings import (
                Conversion,
                FormattedString,
                format_value,
                string_parts,
            )

            if op == "CONVERT_VALUE":
                stack.append(Conversion(str(stack.pop()), instruction.arg))
            elif op == "BUILD_STRING":
                segments = [stack.pop() for _ in range(instruction.arg)][::-1]
                stack.append(
                    FormattedString(
                        tuple(
                            part
                            for segment in segments
                            for part in string_parts(segment)
                        )
                    )
                )
            else:
                spec = (
                    stack.pop()
                    if op == "FORMAT_WITH_SPEC"
                    or (op == "FORMAT_VALUE" and instruction.arg & 4)
                    else None
                )
                kind = instruction.arg & 3 if op == "FORMAT_VALUE" else 0
                stack.append(format_value(stack.pop(), kind, spec))
        elif op in {"LIST_EXTEND", "LIST_APPEND", "LIST_TO_TUPLE"} or (
            op == "CALL_INTRINSIC_1" and instruction.arg == 6
        ):
            from pydecall.backends.sequence_regions import Expansion, ListBuilder

            if op in {"LIST_TO_TUPLE", "CALL_INTRINSIC_1"}:
                builder = stack.pop()
                if not isinstance(builder, ListBuilder):
                    raise DecompilationError("Tuple conversion is not a list builder")
                stack.append(_Tuple(builder.parts(), breaks=builder.breaks))
            else:
                item = stack.pop()
                if (
                    instruction.arg != 1
                    or not stack
                    or not isinstance(stack[-1], ListBuilder)
                ):
                    raise DecompilationError("List mutation stack shape not modeled")
                builder = stack.pop()
                if op == "LIST_EXTEND":
                    constants = (
                        item.items
                        if isinstance(item, _Tuple) and item.constants is not None
                        else None
                    )
                    item = Expansion(str(item), constants)
                else:
                    item = str(item)
                stack.append(
                    ListBuilder(
                        builder.items + (item,), builder.separator, builder.breaks
                    )
                )
        elif op == "UNPACK_SEQUENCE":
            from pydecall.backends.loop_bindings import loop_binding

            if len(stack) != 1:
                raise DecompilationError("Unpack assignment stack prefix not modeled")
            instructions, index, target_name = loop_binding(
                instructions, index - 1, end, private_class=private_class
            )
            lines.append(f"{target_name} = {stack.pop()}")
        elif op == "BUILD_SLICE":
            if instruction.arg not in {2, 3}:
                raise DecompilationError("Invalid slice operand count")
            stack.append(
                _Slice(tuple(str(stack.pop()) for _ in range(instruction.arg))[::-1])
            )
        elif op == "BINARY_SLICE":
            stop, start, container = stack.pop(), stack.pop(), stack.pop()
            stack.append(f"{container}[{start}:{stop}]")
        elif op == "STORE_SLICE":
            stop, start, container, expression = (
                stack.pop(),
                stack.pop(),
                stack.pop(),
                stack.pop(),
            )
            lines.append(f"{container}[{start}:{stop}] = {expression}")
        elif op == "YIELD_VALUE":
            if (
                instruction.arg not in {0, 1, 2}
                and not (instruction.arg is None and sys.version_info[:2] < (3, 12))
            ) or not stack:
                raise DecompilationError("Generator yield operand shape differs")
            stack.append(f"(yield {stack.pop()})")
        elif op == "STORE_SUBSCR":
            key, container, expression = stack.pop(), stack.pop(), stack.pop()
            lines.append(f"{container}[{key}] = {expression}")
        elif op == "BINARY_SUBSCR":
            key, container = stack.pop(), stack.pop()
            stack.append(f"{container}[{key}]")
        elif op == "BINARY_OP":
            right, left = stack.pop(), stack.pop()
            operator = instruction.argrepr
            if operator == "[]":
                stack.append(f"{left}[{right}]")
            elif operator.endswith("="):
                stack.append(_Augment(left, operator, right))
            else:
                stack.append(f"({left} {operator} {right})")
        elif op in {"COMPARE_OP", "IS_OP", "CONTAINS_OP"}:
            right, left = stack.pop(), stack.pop()
            if op == "COMPARE_OP":
                operator = instruction.argrepr
                if operator.startswith("bool(") and operator.endswith(")"):
                    operator = operator[5:-1]
            elif op == "IS_OP":
                operator = "is not" if instruction.arg else "is"
            else:
                operator = "not in" if instruction.arg else "in"
            stack.append(f"({left} {operator} {right})")
        elif op in {"UNARY_NOT", "UNARY_NEGATIVE", "UNARY_INVERT"}:
            operator = {
                "UNARY_NOT": "not ",
                "UNARY_NEGATIVE": "-",
                "UNARY_INVERT": "~",
            }[op]
            stack.append(f"({operator}{stack.pop()})")
        elif op in {
            "POP_JUMP_IF_FALSE",
            "POP_JUMP_IF_TRUE",
            "POP_JUMP_IF_NONE",
            "POP_JUMP_IF_NOT_NONE",
        }:
            condition = stack.pop()
            if loop_breaks and index - 1 in loop_breaks:
                if stack:
                    raise DecompilationError("Conditional break has a stack prefix")
                # A false edge out of an iteration can encode the else-break
                # of a terminal if/else, rather than an inverted break guard.
                latch = end
                while latch < len(instructions) and instructions[latch].opname in {
                    "EXTENDED_ARG",
                    "NOT_TAKEN",
                }:
                    latch += 1
                if (
                    sys.version_info[:2] >= (3, 14)
                    and op == "POP_JUMP_IF_FALSE"
                    and loop_head is not None
                    and latch < len(instructions)
                    and instructions[latch].opname == "JUMP_BACKWARD"
                    and instructions[latch].jump_target == loop_head
                    and offsets.get(instruction.jump_target, -1) >= end
                ):
                    body = _render(
                        instructions,
                        offsets,
                        index,
                        end,
                        module=module,
                        private_class=private_class,
                        loop_head=loop_head,
                        loop_breaks=loop_breaks,
                    )
                    lines.append(f"if {condition}:\n" + _block(body))
                    lines.append("else:\n    break")
                    index = end
                    continue
                if op == "POP_JUMP_IF_FALSE":
                    condition = f"not ({condition})"
                elif op == "POP_JUMP_IF_NONE":
                    condition = f"({condition}) is None"
                elif op == "POP_JUMP_IF_NOT_NONE":
                    condition = f"({condition}) is not None"
                lines.append(f"if {condition}:\n    break")
                continue
            target = offsets.get(instruction.jump_target)
            if not stack:
                from pydecall.backends.boolean_regions import reduce_boolean_condition

                condition, instruction, index, target = reduce_boolean_condition(
                    instructions,
                    offsets,
                    index,
                    end,
                    instruction,
                    condition,
                    _render,
                    module=module,
                    expression_start=expression_start,
                )
                op = instruction.opname
            if (
                not stack
                and op
                in {
                    "POP_JUMP_IF_TRUE",
                    "POP_JUMP_IF_FALSE",
                    "POP_JUMP_IF_NOT_NONE",
                    "POP_JUMP_IF_NONE",
                }
                and target is not None
                and index < target <= end
            ):
                from pydecall.backends.assertion_regions import assertion_message

                message = assertion_message(
                    instructions,
                    index,
                    target,
                    lambda begin, finish, items=instructions: _render(
                        items,
                        offsets,
                        begin,
                        finish,
                        module=module,
                        private_class=private_class,
                        expression_only=True,
                    )[0],
                )
                if message is not None:
                    if op == "POP_JUMP_IF_FALSE":
                        condition = f"not ({condition})"
                    elif op == "POP_JUMP_IF_NOT_NONE":
                        condition = f"({condition}) is not None"
                    elif op == "POP_JUMP_IF_NONE":
                        condition = f"({condition}) is None"
                    lines.append(f"assert {condition}{message}")
                    index = target
                    continue
            if stack and target is not None and index < target < end:
                from pydecall.backends.exception_common import signature

                left_end, right_end = target, end
                while (
                    left_end > index
                    and right_end > target
                    and instructions[left_end - 1].jump_target is None
                    and instructions[right_end - 1].jump_target is None
                    and signature(instructions[left_end - 1])
                    == signature(instructions[right_end - 1])
                ):
                    left_end -= 1
                    right_end -= 1
                terminal = instructions[end - 1]
                if left_end < target and (
                    terminal.opname == "RETURN_VALUE"
                    or (terminal.opname, terminal.arg) == ("RAISE_VARARGS", 1)
                ):
                    try:
                        yes = _render(
                            instructions,
                            offsets,
                            index,
                            left_end,
                            module=module,
                            private_class=private_class,
                            expression_only=True,
                        )[0]
                        no = _render(
                            instructions,
                            offsets,
                            target,
                            right_end,
                            module=module,
                            private_class=private_class,
                            expression_only=True,
                        )[0]
                    except (DecompilationError, IndexError):
                        pass
                    else:
                        test = str(condition)
                        if op == "POP_JUMP_IF_TRUE":
                            test = f"not ({test})"
                        elif op == "POP_JUMP_IF_NONE":
                            test = f"({test}) is not None"
                        elif op == "POP_JUMP_IF_NOT_NONE":
                            test = f"({test}) is None"
                        stack.append(f"({yes} if {test} else {no})")
                        index = right_end
                        continue
            if target is not None and index < target < end:
                tail = instructions[target - 1]
                join = offsets.get(tail.jump_target)
                if (
                    tail.opname == "JUMP_FORWARD"
                    and join is not None
                    and target < join <= end
                ):
                    try:
                        yes = _render(
                            instructions,
                            offsets,
                            index,
                            target - 1,
                            module=module,
                            private_class=private_class,
                            expression_only=True,
                        )[0]
                        no = _render(
                            instructions,
                            offsets,
                            target,
                            join,
                            module=module,
                            private_class=private_class,
                            expression_only=True,
                        )[0]
                    except (DecompilationError, IndexError):
                        pass  # A statement if/else must use the statement recognizer.
                    else:
                        test = str(condition)
                        if op == "POP_JUMP_IF_TRUE":
                            test = f"not ({test})"
                        elif op == "POP_JUMP_IF_NONE":
                            test = f"({test}) is not None"
                        elif op == "POP_JUMP_IF_NOT_NONE":
                            test = f"({test}) is None"
                        stack.append(f"({yes} if {test} else {no})")
                        index = join
                        continue
            if stack:
                raise DecompilationError(
                    "Conditional expression stack merge not implemented"
                )
            target = offsets.get(instruction.jump_target)
            if loop_head is not None and instruction.jump_target == loop_head:
                test = str(condition)
                if op == "POP_JUMP_IF_TRUE":
                    test = f"not ({test})"
                elif op == "POP_JUMP_IF_NONE":
                    test = f"({test}) is not None"
                elif op == "POP_JUMP_IF_NOT_NONE":
                    test = f"({test}) is None"
                body = _render(
                    instructions,
                    offsets,
                    index,
                    end,
                    module=module,
                    private_class=private_class,
                    loop_head=loop_head,
                    loop_breaks=loop_breaks,
                )
                lines.append(f"if {test}:\n" + _block(body))
                index = end
                continue
            if target is None or not index <= target <= end:
                raise DecompilationError("Backward or escaping conditional region")
            if (
                op
                in {
                    "POP_JUMP_IF_TRUE",
                    "POP_JUMP_IF_NONE",
                    "POP_JUMP_IF_NOT_NONE",
                }
                and loop_head is not None
                and index < target < end
                and instructions[target - 1].opname
                in {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
                and instructions[target - 1].jump_target == loop_head
                and all(
                    item.opname in {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
                    for item in instructions[index : target - 1]
                )
            ):
                body_end = end
                if (
                    instructions[end - 1].opname
                    in {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
                    and instructions[end - 1].jump_target == loop_head
                ):
                    body_end -= 1
                body = _render(
                    instructions,
                    offsets,
                    target,
                    body_end,
                    module=module,
                    private_class=private_class,
                    loop_head=loop_head,
                    loop_breaks=loop_breaks,
                )
                test = str(condition)
                if op == "POP_JUMP_IF_NONE":
                    test = f"({test}) is None"
                elif op == "POP_JUMP_IF_NOT_NONE":
                    test = f"({test}) is not None"
                lines.append(f"if {test}:\n" + _block(body))
                index = end
                continue
            if op == "POP_JUMP_IF_TRUE":
                condition = f"not ({condition})"
            elif op == "POP_JUMP_IF_NONE":
                condition = f"({condition}) is not None"
            elif op == "POP_JUMP_IF_NOT_NONE":
                condition = f"({condition}) is None"
            tail = instructions[target - 1] if target > index else None
            if (
                sys.version_info[:2] >= (3, 14)
                and target + 2 == end
                and instructions[target].opname
                in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
                and instructions[target].argval is None
                and instructions[target + 1].opname == "RETURN_VALUE"
                and target - 2 >= index
                and instructions[target - 2].opname
                in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
                and instructions[target - 2].argval is None
                and instructions[target - 1].opname == "RETURN_VALUE"
            ):
                head = instructions[expression_start].offset
                backedges = [
                    i
                    for i in range(index, target - 2)
                    if instructions[i].opname == "JUMP_BACKWARD"
                    and instructions[i].jump_target == head
                ]
                if backedges:
                    body = _render(
                        instructions,
                        offsets,
                        index,
                        target,
                        module=module,
                        private_class=private_class,
                        loop_head=head,
                        loop_breaks={target - 2: target},
                    )
                    lines.append(f"while {condition}:\n" + _block(body))
                    if target - 3 >= index and instructions[target - 3].opname == "NOP":
                        lines.append("return None")
                    index = end
                    continue
            if (
                (sys.version_info[:2] < (3, 10) or sys.version_info[:2] >= (3, 14))
                and tail is not None
                and tail.opname == "JUMP_BACKWARD"
                and tail.jump_target == instructions[expression_start].offset
            ):
                breaks, join = while_break_regions(
                    instructions,
                    offsets,
                    index,
                    target - 1,
                    target,
                    end,
                )
                body = _render(
                    while_condition_view(
                        instructions,
                        index,
                        target - 1,
                        tail.jump_target,
                        tail.jump_target,
                    ),
                    offsets,
                    index,
                    target - 1,
                    module=module,
                    private_class=private_class,
                    loop_head=tail.jump_target,
                    loop_breaks=breaks,
                )
                lines.append(f"while {condition}:\n" + _block(body))
                if join > target:
                    otherwise = _render(
                        instructions,
                        offsets,
                        target,
                        join,
                        module=module,
                        private_class=private_class,
                    )
                    lines.append("else:\n" + _block(otherwise))
                index = join
                continue
            if (
                sys.version_info[:2] in {(3, 10), (3, 11)}
                and tail is not None
                and tail.opname
                in {
                    "POP_JUMP_IF_TRUE",
                    "POP_JUMP_IF_FALSE",
                    "POP_JUMP_IF_NONE",
                    "POP_JUMP_IF_NOT_NONE",
                }
                and tail.jump_target == instructions[index].offset
            ):
                from pydecall.backends.loop_regions import repeated_while_condition

                repeat_start = repeated_while_condition(
                    instructions,
                    offsets,
                    expression_start,
                    instruction,
                    target - 1,
                    historical=True,
                )
                if repeat_start is None or repeat_start < index:
                    raise DecompilationError("Historical while condition copies differ")
                breaks, join = while_break_regions(
                    instructions, offsets, index, repeat_start, target, end
                )
                body = _render(
                    while_condition_view(
                        instructions,
                        index,
                        repeat_start,
                        instructions[expression_start].offset,
                        instructions[repeat_start].offset,
                    ),
                    offsets,
                    index,
                    repeat_start,
                    module=module,
                    private_class=private_class,
                    loop_head=instructions[repeat_start].offset,
                    loop_breaks=breaks,
                )
                lines.append(f"while {condition}:\n" + _block(body))
                if join > target:
                    other = _render(
                        instructions,
                        offsets,
                        target,
                        join,
                        module=module,
                        private_class=private_class,
                    )
                    lines.append("else:\n" + _block(other))
                index = join
                continue
            loop_tail_index = target - 1
            # A try-else continuation may sit beyond the loop's padded exit.
            # The repeated-condition recognizer still proves both copies.
            while loop_tail_index > index and instructions[loop_tail_index].opname in {
                "NOP",
                "NOT_TAKEN",
            }:
                loop_tail_index -= 1
            if (
                tail is not None
                and tail.opname == "RETURN_CONST"
                and target < end
                and target - 2 >= index
                and instructions[target - 2].opname == "JUMP_BACKWARD"
                and instructions[target].opname == "RETURN_CONST"
                and instructions[target].arg == tail.arg
            ):
                # CPython may duplicate the implicit return at both loop exits.
                loop_tail_index -= 1
            loop_tail = instructions[loop_tail_index]
            if (
                loop_tail.opname == "JUMP_BACKWARD"
                and loop_tail.jump_target == instructions[index].offset
                and loop_tail_index - 1 >= index
            ):
                from pydecall.backends.loop_regions import repeated_while_condition

                repeat_start = repeated_while_condition(
                    instructions,
                    offsets,
                    expression_start,
                    instruction,
                    loop_tail_index,
                )
                if repeat_start is None or repeat_start < index:
                    raise DecompilationError(
                        "While-loop repeated condition is not verified"
                    )
                breaks, join = while_break_regions(
                    instructions,
                    offsets,
                    index,
                    repeat_start,
                    target,
                    end,
                )
                body = _render(
                    while_condition_view(
                        instructions,
                        index,
                        repeat_start,
                        instructions[expression_start].offset,
                        instructions[repeat_start].offset,
                    ),
                    offsets,
                    index,
                    repeat_start,
                    module=module,
                    private_class=private_class,
                    loop_head=instructions[repeat_start].offset,
                    loop_breaks=breaks,
                )
                lines.append(f"while {condition}:\n" + _block(body))
                if join > target:
                    otherwise = _render(
                        instructions,
                        offsets,
                        target,
                        join,
                        module=module,
                        private_class=private_class,
                    )
                    lines.append("else:\n" + _block(otherwise))
                if (
                    join == end - 1
                    and join > 0
                    and breaks
                    and instructions[join].opname == "RETURN_CONST"
                    and instructions[join].argval is None
                    and instructions[join - 1].opname == "RETURN_CONST"
                    and instructions[join - 1].argval is None
                ):
                    index = end
                else:
                    index = join
                continue
            if sys.version_info[:2] < (3, 10) or sys.version_info[:2] >= (3, 14):
                head = instructions[expression_start].offset
                if any(
                    item.opname == "JUMP_BACKWARD" and item.jump_target == head
                    for item in instructions[index:target]
                ):
                    breaks, join = while_break_regions(
                        instructions, offsets, index, target, target, end
                    )
                    marker = target - 1
                    if (
                        join == target
                        and marker > index
                        and instructions[marker].opname == "NOP"
                        and instructions[marker - 1].opname == "JUMP_BACKWARD"
                        and instructions[marker - 1].jump_target == head
                        and any(
                            item.opname.startswith("POP_JUMP")
                            and item.jump_target == instructions[marker].offset
                            for item in instructions[index:marker]
                        )
                    ):
                        # The final break falls into the shared exit. Unlike
                        # an ordinary padding NOP, it is bypassed by the latch.
                        breaks[marker] = target
                    body = _render(
                        instructions,
                        offsets,
                        index,
                        target,
                        module=module,
                        private_class=private_class,
                        loop_head=head,
                        loop_breaks=breaks,
                    )
                    lines.append(f"while {condition}:\n" + _block(body))
                    if join > target:
                        otherwise = _render(
                            instructions,
                            offsets,
                            target,
                            join,
                            module=module,
                            private_class=private_class,
                        )
                        lines.append("else:\n" + _block(otherwise))
                    index = join
                    continue
            tail_is_break = bool(
                loop_breaks
                and any(
                    index <= marker < target and resume == target
                    for marker, resume in loop_breaks.items()
                )
            )
            from pydecall.backends.conditional_regions import mixed_branch_join

            shared_join = mixed_branch_join(
                instructions,
                offsets,
                index,
                target,
                end,
                loop_breaks,
            )
            if shared_join is not None:
                view_offsets = dict(offsets)
                view_offsets[instructions[shared_join].offset] = target
                try:
                    positive = _render(
                        instructions,
                        view_offsets,
                        index,
                        target,
                        module=module,
                        private_class=private_class,
                        loop_head=loop_head,
                        loop_breaks=loop_breaks,
                    )
                    negative = _render(
                        instructions,
                        offsets,
                        target,
                        shared_join,
                        module=module,
                        private_class=private_class,
                        loop_head=loop_head,
                        loop_breaks=loop_breaks,
                    )
                except (DecompilationError, IndexError):
                    pass
                else:
                    lines.append(f"if {condition}:\n" + _block(positive))
                    if negative:
                        lines.append("else:\n" + _block(negative))
                    index = shared_join
                    continue
            if tail is not None and tail.opname == "JUMP_FORWARD" and not tail_is_break:
                join = offsets.get(tail.jump_target)
                if join is None or not target <= join <= end:
                    raise DecompilationError(
                        "Conditional join escapes the current region"
                    )
                arm_offsets = dict(offsets)
                if join < len(instructions):
                    arm_offsets[instructions[join].offset] = target - 1
                positive = _render(
                    instructions,
                    arm_offsets,
                    index,
                    target - 1,
                    module=module,
                    private_class=private_class,
                    loop_head=loop_head,
                    loop_breaks=loop_breaks,
                )
                negative = _render(
                    instructions,
                    offsets,
                    target,
                    join,
                    module=module,
                    private_class=private_class,
                    loop_head=loop_head,
                    loop_breaks=loop_breaks,
                )
                lines.append(f"if {condition}:\n" + _block(positive))
                if negative:
                    lines.append("else:\n" + _block(negative))
                index = join
            else:
                positive = _render(
                    instructions,
                    offsets,
                    index,
                    target,
                    module=module,
                    private_class=private_class,
                    loop_head=loop_head,
                    loop_breaks=loop_breaks,
                )
                lines.append(f"if {condition}:\n" + _block(positive))
                # A terminal true arm permits the remaining region to form an else.
                # This also preserves the implicit module return in both arms.
                from pydecall.backends.conditional_regions import branch_falls_through

                if (
                    tail is not None
                    and (
                        tail.opname in {"RETURN_VALUE", "RETURN_CONST", "REGION_EXIT"}
                        or (
                            tail.opname == "JUMP_BACKWARD"
                            and tail.jump_target == loop_head
                        )
                        or tail_is_break
                    )
                    and not branch_falls_through(instructions, offsets, index, target)
                ):
                    negative = _render(
                        instructions,
                        offsets,
                        target,
                        end,
                        module=module,
                        private_class=private_class,
                        loop_head=loop_head,
                        loop_breaks=loop_breaks,
                    )
                    if (
                        not module
                        and (3, 12) <= sys.version_info[:2] < (3, 14)
                        and tail.opname == "RETURN_VALUE"
                        and instructions[end - 1].opname == "RETURN_VALUE"
                        and len(positive) == len(negative) == 1
                        and positive[0].startswith("return ")
                        and negative[0].startswith("return ")
                    ):
                        # RETURN_VALUE (not RETURN_CONST) may encode a conditional
                        # expression. Preserve that form to avoid compiler folding.
                        lines[-1] = (
                            f"return ({positive[0][7:]} if {condition} "
                            f"else {negative[0][7:]})"
                        )
                    elif negative:
                        lines.append("else:\n" + _block(negative))
                    index = end
                else:
                    index = target
        elif op == "MAKE_FUNCTION":
            flags = instruction.arg or 0
            if flags & ~15:
                raise DecompilationError("Unknown function creation flags")
            if sys.version_info[:2] < (3, 11):
                qualified_name = stack.pop()
                if not isinstance(qualified_name, str):
                    raise DecompilationError("Function qualified name is not a literal")
            function_code = stack.pop()
            if not isinstance(function_code, types.CodeType):
                raise DecompilationError("MAKE_FUNCTION requires a code object")
            kwdefaults = ()
            defaults = ()
            annotations = ()
            if flags & 8:
                closure = stack.pop()
                if (
                    not isinstance(closure, _Closure)
                    or closure.names != function_code.co_freevars
                ):
                    raise DecompilationError(
                        "Closure cells do not match the function's free variables"
                    )
            if flags & 4:
                annotations = _annotation_items(stack.pop(), function_code)
            if flags & 2:
                mapping = stack.pop()
                if not isinstance(mapping, _Mapping):
                    raise DecompilationError(
                        "Keyword defaults require a reconstructed mapping"
                    )
                kwdefaults = mapping.items
            if flags & 1:
                sequence = stack.pop()
                if not isinstance(sequence, _Tuple):
                    raise DecompilationError(
                        "Positional defaults require a reconstructed tuple"
                    )
                defaults = sequence.items
            stack.append(
                _Function(function_code, defaults, kwdefaults, annotations=annotations)
            )
        elif op == "SET_FUNCTION_ATTRIBUTE":
            function = stack.pop()
            attribute = stack.pop()
            if not isinstance(function, _Function):
                raise DecompilationError(
                    "Function attribute requires a reconstructed function"
                )
            if instruction.arg == 1 and isinstance(attribute, _Tuple):
                function = replace(function, defaults=attribute.items)
            elif instruction.arg == 2 and isinstance(attribute, _Mapping):
                function = replace(function, kwdefaults=attribute.items)
            elif instruction.arg == 4:
                function = replace(
                    function, annotations=_annotation_items(attribute, function.code)
                )
            elif instruction.arg == 16:
                function = replace(
                    function,
                    annotations=_deferred_annotations(attribute, function.code),
                )
            elif (
                instruction.arg == 8
                and isinstance(attribute, _Closure)
                and attribute.names == function.code.co_freevars
            ):
                pass
            else:
                raise DecompilationError("Unsupported or mismatched function attribute")
            stack.append(function)
        elif op == "JUMP_BACKWARD" and instruction.jump_target == loop_head:
            if stack:
                raise DecompilationError(
                    "Continue edge has an unbalanced expression stack"
                )
            lines.append("continue")
        elif op in {
            "STORE_NAME",
            "STORE_GLOBAL",
            "STORE_FAST",
            "STORE_DEREF",
            "STORE_FAST_LOAD_FAST",
        }:
            if op == "STORE_FAST_LOAD_FAST":
                value, next_load = value
            expression = stack.pop()
            if isinstance(expression, _Augment):
                if expression.left != value or not str(value).isidentifier():
                    raise DecompilationError(
                        "In-place operation lvalue does not match its store"
                    )
                lines.append(f"{value} {expression.operator} {expression.right}")
            elif isinstance(expression, _Class):
                if expression.code.co_name != value:
                    raise DecompilationError("Class binding/name mismatch")
                class_arguments = expression.bases + tuple(
                    name + "=" + source for name, source in expression.keywords
                )
                bases = (
                    "(" + ", ".join(class_arguments) + ")" if class_arguments else ""
                )
                body = _translate(expression.code, module=False, class_body=True)
                lines.append(
                    f"class {value}{bases}:\n" + textwrap.indent(body.rstrip(), "    ")
                )
            elif isinstance(expression, _Function):
                function_name = expression.code.co_name
                if function_name == "<lambda>":
                    lines.append(f"{value} = {expression}")
                    if op == "STORE_FAST_LOAD_FAST":
                        stack.append(next_load)
                    continue
                expected_binding = function_name
                if (
                    private_class
                    and function_name.startswith("__")
                    and not function_name.endswith("__")
                    and private_class.lstrip("_")
                ):
                    expected_binding = "_" + private_class.lstrip("_") + function_name
                if expected_binding != value:
                    raise DecompilationError("Function binding/name mismatch")
                parameters = _parameters(
                    expression.code,
                    expression.defaults,
                    expression.kwdefaults,
                    expression.annotations,
                )
                returns = dict(expression.annotations).get("return")
                body = _translate(
                    expression.code, module=False, lexical_class=private_class
                )
                lines.append(
                    "".join(
                        "@" + decorator + "\n" for decorator in expression.decorators
                    )
                    + (
                        "async "
                        if expression.code.co_flags
                        & (inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR)
                        else ""
                    )
                    + f"def {function_name}({parameters})"
                    + (" -> " + returns if returns else "")
                    + ":\n"
                    + textwrap.indent(body.rstrip(), "    ")
                )
            else:
                lines.append(f"{value} = {expression}")
            if op == "STORE_FAST_LOAD_FAST":
                stack.append(next_load)
        elif op == "POP_TOP":
            if not stack and loop_head is not None:
                from pydecall.backends.loop_regions import (
                    iterator_constant_return_cleanup,
                )

                returned = iterator_constant_return_cleanup(
                    instructions, index - 1, end
                )
                if returned is not None:
                    index = returned
                    continue
            lines.append(stack.pop())
        elif op in {"DELETE_NAME", "DELETE_GLOBAL", "DELETE_FAST", "DELETE_DEREF"}:
            lines.append(f"del {value}")
        elif op == "DELETE_SUBSCR":
            key, owner = stack.pop(), stack.pop()
            lines.append(f"del ({owner})[{key}]")
        elif op == "DELETE_ATTR":
            prefix = "_" + private_class.lstrip("_") if private_class else ""
            if prefix and value.startswith(prefix + "__") and not value.endswith("__"):
                value = value[len(prefix) :]
            lines.append(f"del ({stack.pop()}).{value}")
        elif op == "RAISE_VARARGS":
            if instruction.arg == 0:
                lines.append("raise")
            elif instruction.arg == 1:
                lines.append(f"raise {stack.pop()}")
            elif instruction.arg == 2:
                cause, error = stack.pop(), stack.pop()
                lines.append(f"raise {error} from {cause}")
            else:
                raise DecompilationError("Invalid raise argument count")
        elif op == "REGION_EXIT":
            if stack:
                raise UnbalancedStackError(
                    "Finalizer region exit has a live expression"
                )
        elif op == "RETURN_CONST":
            if not module:
                from pydecall.backends.generator_regions import ASYNC_RETURN

                lines.append(
                    "return"
                    if instruction.argrepr == ASYNC_RETURN
                    else f"return {value!r}"
                )
            elif value is not None:
                raise DecompilationError("Non-None module return")
        elif op == "RETURN_VALUE":
            expression = stack.pop()
            if not module:
                lines.append(f"return {expression}")
            elif expression != "None":
                raise DecompilationError("Non-None module return")
        else:
            raise DecompilationError(
                f"Unsupported opcode {op} at offset {instruction.offset}"
            )
    if keyword_names is not None:
        raise DecompilationError("Unconsumed keyword-call metadata")
    if expression_only:
        if len(stack) != 1 or lines:
            raise DecompilationError("Expected one balanced exception-type expression")
        return [str(stack.pop())]
    if stack and tail_return:
        if module or len(stack) != 1:
            raise DecompilationError("Invalid held return value in try region")
        value = stack.pop()
        if value is not _RETURN_REGION:
            lines.append(f"return {value}")
    if stack:
        raise UnbalancedStackError("Unbalanced bytecode stack")
    return lines
