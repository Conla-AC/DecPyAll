"""Identify compiler-owned class scaffolding without deleting user statements."""

import ast
import inspect
import sys
import types
from collections import defaultdict, deque
from dataclasses import replace

from pydecall.core.errors import DecompilationError


def align_class_lines(source: str, original: types.CodeType) -> str:
    """Preserve 3.13 class __firstlineno__ constants with real source padding.

    Never discard that constant from verification. If generated statements already
    exceed a required line, refuse instead of publishing mismatched metadata.
    """
    targets = defaultdict(deque)

    def collect(code):
        for value in code.co_consts:
            if not isinstance(value, types.CodeType):
                continue
            if not value.co_flags & inspect.CO_NEWLOCALS and {
                "__module__",
                "__qualname__",
                "__firstlineno__",
            } <= set(value.co_names):
                targets[value.co_qualname].append(value.co_firstlineno)
            collect(value)

    collect(original)
    if not targets:
        return source
    sites = []

    class Visitor(ast.NodeVisitor):
        prefix = ""

        def visit_FunctionDef(self, node):
            before = self.prefix
            self.prefix += node.name + ".<locals>."
            for statement in node.body:
                self.visit(statement)
            self.prefix = before

        def visit_ClassDef(self, node):
            name = self.prefix + node.name
            if not targets[name]:
                raise DecompilationError(
                    "Cannot establish original class line identity"
                )
            sites.append((node.lineno, targets[name].popleft()))
            before = self.prefix
            self.prefix = name + "."
            for statement in node.body:
                self.visit(statement)
            self.prefix = before

    Visitor().visit(ast.parse(source))
    lines = source.splitlines(keepends=True)
    added = 0
    for current, desired in sorted(sites):
        padding = desired - current - added
        if padding < 0:
            # A bounded source repair may consume reserved blank separators.
            # Only immediately preceding blank lines can be removed; executable
            # statements and string literals are never compacted.
            needed = -padding
            at = current - 1 + added
            if at < needed or any(line.strip() for line in lines[at - needed : at]):
                raise DecompilationError(
                    "Class source-line layout cannot be preserved exactly"
                )
            del lines[at - needed : at]
            added -= needed
            padding = 0
        lines[current - 1 + added : current - 1 + added] = ["\n"] * padding
        added += padding
    return "".join(lines)


def class_body_instructions(code, instructions):
    result = list(instructions)
    classcell_tail = False
    if "__class__" in code.co_cellvars and len(result) >= 4:
        tail = result[-4:]
        classcell_tail = (
            tail[0].opname in {"LOAD_CLOSURE", "LOAD_FAST", "LOAD_FAST_BORROW"}
            and tail[0].argval == "__class__"
            and tail[1].opname == "COPY"
            and tail[1].arg == 1
            and tail[2].opname == "STORE_NAME"
            and tail[2].argval == "__classcell__"
            and tail[3].opname == "RETURN_VALUE"
        )
        if classcell_tail:
            for index in range(len(result) - 4, len(result) - 1):
                result[index] = replace(result[index], opname="NOP")
            result[-1] = replace(result[-1], opname="RETURN_CONST", argval=None)
    index = 0
    while index < len(result) and result[index].opname in {
        "RESUME",
        "MAKE_CELL",
        "COPY_FREE_VARS",
    }:
        index += 1
    expected = [
        ("LOAD_NAME", "__name__", "__module__"),
        ("LOAD_CONST", getattr(code, "co_qualname", code.co_name), "__qualname__"),
    ]
    if sys.version_info[:2] >= (3, 13):
        expected.append(("LOAD_CONST", code.co_firstlineno, "__firstlineno__"))
    for load_op, value, name in expected:
        load_ops = {load_op}
        if sys.version_info[:2] >= (3, 14) and name == "__firstlineno__":
            load_ops.add("LOAD_SMALL_INT")
        if (
            index + 1 >= len(result)
            or result[index].opname not in load_ops
            or result[index].argval != value
            or result[index + 1].opname != "STORE_NAME"
            or result[index + 1].argval != name
        ):
            raise DecompilationError(
                "Class compiler prologue does not match expected layout"
            )
        for offset in (index, index + 1):
            result[offset] = replace(result[offset], opname="NOP")
        index += 2
    if sys.version_info[:2] >= (3, 14) and "__classdict__" in code.co_cellvars:
        if (
            result[index].opname != "LOAD_LOCALS"
            or result[index + 1].opname != "STORE_DEREF"
            or result[index + 1].argval != "__classdict__"
        ):
            raise DecompilationError("Class dictionary-cell prologue not implemented")
        result[index] = replace(result[index], opname="NOP")
        result[index + 1] = replace(result[index + 1], opname="NOP")
        index += 2
    if sys.version_info[:2] >= (3, 13):
        # Only the final compiler-owned static-attribute pair is suppressed.
        # The class statement regenerates it from actual self attribute stores.
        if sys.version_info[:2] >= (3, 14):
            if not classcell_tail and (
                result[-1].opname != "RETURN_VALUE"
                or result[-2].opname not in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
                or result[-2].argval is not None
            ):
                raise DecompilationError("Class return metadata not implemented")
            tail = len(result) - (6 if classcell_tail else 4)
            if "__classdict__" in code.co_cellvars:
                if (
                    result[tail].opname != "LOAD_FAST_BORROW"
                    or result[tail].argval != "__classdict__"
                    or result[tail + 1].opname != "STORE_NAME"
                    or result[tail + 1].argval != "__classdictcell__"
                ):
                    raise DecompilationError(
                        "Class dictionary-cell epilogue not implemented"
                    )
                result[tail] = replace(result[tail], opname="NOP")
                result[tail + 1] = replace(result[tail + 1], opname="NOP")
                tail -= 2
        else:
            tail = len(result) - (6 if classcell_tail else 3)
        if (
            tail >= index
            and result[tail].opname == "LOAD_CONST"
            and type(result[tail].argval) is tuple
            and result[tail + 1].opname == "STORE_NAME"
            and result[tail + 1].argval == "__static_attributes__"
            and (
                sys.version_info[:2] >= (3, 14)
                or result[tail + 2].opname == "RETURN_CONST"
                or classcell_tail
            )
        ):
            static_value = result[tail].argval
            for candidate in range(index, tail - 1):
                if not (
                    result[candidate].opname == "LOAD_CONST"
                    and result[candidate].argval == static_value
                    and result[candidate + 1].opname == "STORE_NAME"
                    and result[candidate + 1].argval == "__static_attributes__"
                ):
                    continue
                after_pair = candidate + 2
                dictionary_cell = (
                    "__classdict__" in code.co_cellvars
                    and result[after_pair].opname == "LOAD_FAST_BORROW"
                    and result[after_pair].argval == "__classdict__"
                    and result[after_pair + 1].opname == "STORE_NAME"
                    and result[after_pair + 1].argval == "__classdictcell__"
                )
                after_return = after_pair + 2 if dictionary_cell else after_pair
                following = result[after_return : after_return + 2]
                terminal = bool(
                    following
                    and following[0].opname == "RETURN_CONST"
                    and following[0].argval is None
                )
                terminal = terminal or (
                    len(following) == 2
                    and following[0].opname in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
                    and following[0].argval is None
                    and following[1].opname == "RETURN_VALUE"
                )
                if terminal:
                    result[candidate] = replace(result[candidate], opname="NOP")
                    result[candidate + 1] = replace(result[candidate + 1], opname="NOP")
                    if dictionary_cell:
                        result[after_pair] = replace(result[after_pair], opname="NOP")
                        result[after_pair + 1] = replace(
                            result[after_pair + 1], opname="NOP"
                        )
            result[tail] = replace(result[tail], opname="NOP")
            result[tail + 1] = replace(result[tail + 1], opname="NOP")
        else:
            raise DecompilationError(
                "Class static attribute metadata layout not implemented"
            )
    return tuple(result)
