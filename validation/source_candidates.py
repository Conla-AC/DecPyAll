"""Bounded source repairs for compiler-inlined terminal continuations."""

from __future__ import annotations

import ast
import copy
import dis
import types
from collections import deque


def folded_power_candidates(original, source, *, _tree=None):
    """Try a folded expression only after literal source fails full verification."""
    if len(source) > 1024 * 1024:
        return
    powers = {}
    pending = [original]
    while pending:
        code = pending.pop()
        pending.extend(c for c in code.co_consts if isinstance(c, types.CodeType))
        if not hasattr(code, "co_positions"):
            continue
        if not any(
            type(value) is int
            and value > 255
            and not value & (value - 1)
            and value.bit_length() <= 129
            for value in code.co_consts
        ):
            continue
        positions = None
        for item in dis.get_instructions(code):
            value = item.argval
            if (
                item.opname != "LOAD_CONST"
                or type(value) is not int
                or value <= 255
                or value & (value - 1)
                or value.bit_length() > 129
            ):
                continue
            if positions is None:
                positions = tuple(code.co_positions())
            line, end_line, col, end_col = positions[item.offset // 2]
            if (
                line == end_line
                and col is not None
                and end_col is not None
                and end_col - col != len(str(value))
            ):
                powers[value] = value.bit_length() - 1
    if not powers:
        return
    tree = _tree if _tree is not None else ast.parse(source)
    lines = source.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    edits = []
    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Constant)
            or type(node.value) is not int
            or node.value not in powers
        ):
            continue
        if node.lineno != node.end_lineno:
            continue
        text = lines[node.lineno - 1]
        start = starts[node.lineno - 1] + len(text.encode()[: node.col_offset].decode())
        end = starts[node.lineno - 1] + len(
            text.encode()[: node.end_col_offset].decode()
        )
        edits.append((start, end, f"(2 ** {powers[node.value]})"))
        if len(edits) > 8:
            return
    groups = [edits] + [[edit] for edit in edits] if len(edits) > 1 else [edits]
    for group in groups:
        if not group:
            continue
        candidate = source
        for start, end, expression in sorted(group, reverse=True):
            candidate = candidate[:start] + expression + candidate[end:]
        yield candidate


def implicit_return_candidate(source, scopes, *, _tree=None):
    """Restore a compiler-generated final None return at its own function scope."""
    if len(source) > 1024 * 1024:
        return None
    try:
        tree = _tree if _tree is not None else ast.parse(source)
    except (SyntaxError, RecursionError):
        return None
    lines = source.splitlines(keepends=True)
    changed = False

    def visit_tail(block, branch=None):
        nonlocal changed
        if not block:
            return
        tail = block[-1]
        if isinstance(tail, ast.If):
            visit_tail(tail.body, "body")
            visit_tail(tail.orelse, "orelse")
            return
        if (
            isinstance(tail, ast.Try)
            and not tail.finalbody
            and len(tail.orelse) == 1
            and isinstance(tail.orelse[0], ast.Return)
        ):
            # At function exit both the caught and normal paths can fall
            # through. An explicit else return can reserve a constant slot
            # that an implicit None return never uses.
            visit_tail(tail.orelse, "orelse")
            return
        if not isinstance(tail, ast.Return) or (
            tail.value is not None
            and not (isinstance(tail.value, ast.Constant) and tail.value.value is None)
        ):
            return
        row = tail.lineno - 1
        if lines[row].strip() not in {"return", "return None"}:
            return
        if len(block) == 1:
            if branch == "orelse" and row > 0 and lines[row - 1].strip() == "else:":
                lines[row - 1] = lines[row] = "\n"
            else:
                lines[row] = " " * tail.col_offset + "pass\n"
        else:
            lines[row] = "\n"
            visit_tail(block[:-1], branch)
        changed = True

    for node in ast.walk(tree):
        if (
            not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            or node.name not in scopes
        ):
            continue
        visit_tail(node.body)
    return "".join(lines) if changed else None


def terminal_continue_candidate(source, *, _tree=None):
    """Remove explicit continues only from the final paths of a loop suite.

    Old compilers distinguish explicit continue from falling through the loop's
    final if statement. Keep source text intact for Python 3.8, which has no
    ast.unparse. Never cross a with, try or inner-loop boundary.
    """
    if len(source) > 1024 * 1024:
        return None
    try:
        tree = _tree if _tree is not None else ast.parse(source)
    except (SyntaxError, RecursionError):
        return None
    lines = source.splitlines(keepends=True)
    changes = {}

    def visit_tail(block):
        if not block:
            return
        node = block[-1]
        if isinstance(node, ast.Continue):
            row = node.lineno - 1
            if lines[row].strip() == "continue":
                changes[row] = (
                    " " * node.col_offset + "pass\n" if len(block) == 1 else ""
                )
        elif isinstance(node, ast.If):
            visit_tail(node.body)
            visit_tail(node.orelse)

    for node in ast.walk(tree):
        if isinstance(node, (ast.While, ast.For, ast.AsyncFor)):
            visit_tail(node.body)
    if not changes:
        return None
    for row, replacement in changes.items():
        lines[row] = replacement
    return "".join(lines)


def _parents(tree):
    result = {}
    pending = deque([tree])
    while pending:
        parent = pending.popleft()
        for field, value in ast.iter_fields(parent):
            if isinstance(value, list):
                for child in value:
                    if isinstance(child, ast.AST):
                        result[child] = parent, field
                        pending.append(child)
            elif isinstance(value, ast.AST):
                result[value] = parent, field
                pending.append(value)
    return result


def _scope(node, parents):
    while node in parents:
        node, _ = parents[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.name
    return "<module>"


def _terminal(block):
    if not block:
        return False
    tail = block[-1]
    return isinstance(tail, (ast.Return, ast.Raise)) or (
        isinstance(tail, ast.If) and _terminal(tail.body) and _terminal(tail.orelse)
    )


def _can_float(node, parents):
    if node not in parents:
        return False
    parent, branch = parents[node]
    if not isinstance(parent, ast.If) or branch not in {"body", "orelse"}:
        return False
    selected = getattr(parent, branch)
    alternate = parent.orelse if branch == "body" else parent.body
    return selected[-1] is node and _terminal(alternate)


def hoisted_return_candidates(source, scopes, *, limit=12, _tree=None):
    """Float a return only past if arms whose other path already terminates.

    No loop, try, with, handler or function boundary is crossed. Every candidate
    is tentative until raw target bytecode, names and constants match in full.
    """
    if not hasattr(ast, "unparse") or len(source) > 1024 * 1024:
        return
    try:
        tree = _tree if _tree is not None else ast.parse(source)
    except (SyntaxError, RecursionError):
        return
    parents = _parents(tree)
    nodes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Return)
        and _scope(node, parents) in scopes
        and _can_float(node, parents)
    ]
    nodes.sort(key=lambda node: (node.lineno, node.col_offset))
    emitted = set()
    for original in nodes:
        if len(emitted) >= limit:
            break
        candidate_tree = copy.deepcopy(tree)
        positions = _parents(candidate_tree)
        selected = next(
            node
            for node in ast.walk(candidate_tree)
            if isinstance(node, ast.Return)
            and (node.lineno, node.col_offset) == (original.lineno, original.col_offset)
        )
        parent, branch = positions[selected]
        while isinstance(parent, ast.If):
            body = getattr(parent, branch)
            alternate = parent.orelse if branch == "body" else parent.body
            if (
                body[-1] is not selected
                or not _terminal(alternate)
                or parent not in positions
            ):
                break
            owner, field = positions[parent]
            containing = getattr(owner, field)
            if not isinstance(containing, list):
                break
            body.pop()
            if not body:
                body.append(ast.Pass())
            containing.insert(containing.index(parent) + 1, selected)
            parent, branch = owner, field
        candidate = ast.unparse(ast.fix_missing_locations(candidate_tree)) + "\n"
        if candidate not in emitted:
            emitted.add(candidate)
            yield candidate


def exception_return_candidates(source, scopes, *, limit=8, _tree=None):
    """Restore terminal literal handlers followed by an unprotected return.

    A renderer may emit `except: pass; else: return value; return False`.
    Moving the literal return into falling-through handlers allows the else
    return to follow the try, restoring the compiler's name allocation order.
    Calls and other potentially raising post-handler expressions stay outside.
    """
    if limit < 1 or not hasattr(ast, "unparse") or len(source) > 1024 * 1024:
        return
    try:
        tree = _tree if _tree is not None else ast.parse(source)
    except (SyntaxError, RecursionError):
        return
    parents = _parents(tree)
    selected = []
    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Try)
            or node.finalbody
            or not node.orelse
            or not isinstance(node.orelse[-1], ast.Return)
            or node not in parents
            or _scope(node, parents) not in scopes
        ):
            continue
        owner, field = parents[node]
        suite = getattr(owner, field)
        if not isinstance(suite, list):
            continue
        position = suite.index(node)
        if position + 1 >= len(suite):
            continue
        tail = suite[position + 1]
        if (
            isinstance(tail, ast.Return)
            and (tail.value is None or isinstance(tail.value, ast.Constant))
            and any(not _terminal(handler.body) for handler in node.handlers)
        ):
            selected.append((node.lineno, node.col_offset))
    groups = [[position] for position in selected[: max(0, limit - 1)]]
    if selected and selected not in groups:
        groups.append(selected)
    for group in groups:
        changed = copy.deepcopy(tree)
        for position in group:
            parent_map = _parents(changed)
            node = next(
                item
                for item in ast.walk(changed)
                if isinstance(item, ast.Try)
                and (item.lineno, item.col_offset) == position
            )
            owner, field = parent_map[node]
            suite = getattr(owner, field)
            next_index = suite.index(node) + 1
            terminal = suite[next_index]
            for handler in node.handlers:
                if not _terminal(handler.body):
                    if len(handler.body) == 1 and isinstance(handler.body[0], ast.Pass):
                        handler.body.clear()
                    handler.body.append(copy.deepcopy(terminal))
            suite[next_index] = node.orelse.pop()
        yield ast.unparse(ast.fix_missing_locations(changed)) + "\n"


def terminal_handler_else_candidates(source, scopes, *, limit=8, _tree=None):
    """Restore normal suites after handlers that cannot fall through.

    The compiler allocates names in a try's else suite before handler names.
    Source after a terminal handler can have the same executable edges while
    differing in these bindings. Candidates must pass the complete fingerprint.
    """
    if not hasattr(ast, "unparse") or len(source) > 1024 * 1024:
        return
    tree = _tree if _tree is not None else ast.parse(source)
    parents = _parents(tree)
    selected = []
    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Try)
            or node.finalbody
            or node.orelse
            or not node.handlers
            or not all(_terminal(handler.body) for handler in node.handlers)
            or node not in parents
            or _scope(node, parents) not in scopes
        ):
            continue
        owner, field = parents[node]
        suite = getattr(owner, field)
        if isinstance(suite, list) and suite[-1] is not node:
            selected.append((node.lineno, node.col_offset))
    groups = [[position] for position in selected[: max(0, limit - 1)]]
    if selected and selected not in groups:
        groups.append(selected)
    for group in groups:
        changed = copy.deepcopy(tree)
        for position in reversed(group):
            parent_map = _parents(changed)
            node = next(
                item
                for item in ast.walk(changed)
                if isinstance(item, ast.Try)
                and (item.lineno, item.col_offset) == position
            )
            owner, field = parent_map[node]
            suite = getattr(owner, field)
            next_index = suite.index(node) + 1
            node.orelse = suite[next_index:]
            del suite[next_index:]
        yield ast.unparse(ast.fix_missing_locations(changed)) + "\n"


def implicit_empty_star_candidate(source, scopes, *, _tree=None):
    """Recover compiler-synthesized empty call args without changing the gate.

    An explicit *() enters the constant pool during AST traversal; **kwargs-only
    calls may receive that tuple later during assembly. Only mismatch scopes and
    a bounded set of empty literal star operands are considered.
    """
    if len(source) > 1024 * 1024:
        return None
    try:
        tree = _tree if _tree is not None else ast.parse(source)
    except (SyntaxError, RecursionError):
        return None
    parents = _parents(tree)
    lines = source.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    edits = []
    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Call)
            or not node.keywords
            or not node.args
            or _scope(node, parents) not in scopes
        ):
            continue
        arg = node.args[0]
        if (
            not isinstance(arg, ast.Starred)
            or not isinstance(arg.value, ast.Tuple)
            or arg.value.elts
        ):
            continue
        if arg.lineno != arg.end_lineno:
            continue
        # AST columns are UTF-8 byte offsets; convert them before indexing text.
        line = lines[arg.lineno - 1]
        begin = starts[arg.lineno - 1] + len(line.encode()[: arg.col_offset].decode())
        end = starts[arg.end_lineno - 1] + len(
            line.encode()[: arg.end_col_offset].decode()
        )
        if source[end : end + 2] != ", ":
            continue
        edits.append((begin, end + 2))
    if not 1 <= len(edits) <= 16:
        return None
    for begin, end in sorted(edits, reverse=True):
        source = source[:begin] + source[end:]
    return source


def joined_with_candidate(source, scopes, *, _tree=None):
    """Try a same-line manager header to reproduce compiler instruction fusion.

    A multi-manager with and its immediate nested equivalent have the same
    evaluation/cleanup order. Only exact full recompilation authorizes a change.
    Preserve line count for class first-line constants and do not move suites.
    """
    if len(source) > 1024 * 1024:
        return None
    try:
        tree = _tree if _tree is not None else ast.parse(source)
    except (SyntaxError, RecursionError):
        return None
    parents = _parents(tree)
    lines = source.splitlines(keepends=True)
    edits = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.With, ast.AsyncWith)) or len(node.body) != 1:
            continue
        child = node.body[0]
        if (
            type(child) is not type(node)
            or child.lineno != node.lineno + 1
            or _scope(node, parents) not in scopes
        ):
            continue
        keyword = "async with " if isinstance(node, ast.AsyncWith) else "with "
        outer = lines[node.lineno - 1]
        inner = lines[child.lineno - 1]
        if (
            not outer.strip().endswith(":")
            or not inner.strip().startswith(keyword)
            or not inner.strip().endswith(":")
        ):
            continue
        # Restrict to one physical header line each and a standard four-space
        # nesting step produced by our renderer; reject overlapping edits.
        if child.col_offset != node.col_offset + 4:
            continue
        if any(not (child.end_lineno < a or node.lineno > b) for a, b, _ in edits):
            return None
        edits.append(
            (
                node.lineno,
                child.end_lineno,
                (outer.rstrip()[:-1] + ", " + inner.strip()[len(keyword) :] + "\n"),
            )
        )
    if not 1 <= len(edits) <= 16:
        return None
    for begin, end, header in edits:
        lines[begin - 1] = header
        lines[begin] = "\n"
        for index in range(begin + 1, end):
            line = lines[index]
            if line.strip():
                lines[index] = line[4:]
    return "".join(lines)


def constant_loop_break_candidate(source, scopes, *, _tree=None):
    """Try final constant-loop exits without unparsing unrelated source."""
    if len(source) > 1024 * 1024:
        return None
    tree = _tree if _tree is not None else ast.parse(source)
    lines = source.splitlines(keepends=True)
    changes = []
    loops = []

    class Returns(ast.NodeVisitor):
        def visit_Return(self, node):
            if (
                node.value is None
                or isinstance(node.value, ast.Constant)
                and node.value.value is None
            ) and node.lineno == node.end_lineno:
                if lines[node.lineno - 1].strip() in {"return", "return None"}:
                    changes.append(node)

        def skip(self, node):
            pass

        visit_For = visit_AsyncFor = visit_While = skip
        visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = skip

        def visit_Try(self, node):
            if not node.finalbody:
                self.generic_visit(node)

        visit_TryStar = visit_Try
        visit_With = visit_AsyncWith = skip

    for function in ast.walk(tree):
        if (
            not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
            or function.name not in scopes
        ):
            continue
        loop = function.body[-1] if function.body else None
        if not (
            isinstance(loop, ast.While)
            and not loop.orelse
            and isinstance(loop.test, ast.Constant)
            and loop.test.value in (True, 1)
        ):
            continue
        for statement in loop.body:
            Returns().visit(statement)
        loops.append(loop)
    if not 1 <= len(changes) <= 16:
        return None
    for node in changes:
        lines[node.lineno - 1] = " " * node.col_offset + "break\n"
    # A renderer can place a normal suite after a terminal except. Put that
    # suite back in else without unparsing unrelated line-sensitive code.
    edits = []
    for loop in loops:
        first = loop.body[0]
        if not (
            isinstance(first, ast.Try)
            and first.handlers
            and not first.finalbody
            and not first.orelse
            and len(loop.body) > 1
            and all(handler.body[-1] in changes for handler in first.handlers)
        ):
            continue
        edits.append((first.end_lineno, loop.end_lineno, first.col_offset))
    for start, end, indent in sorted(edits, reverse=True):
        for index in range(start, end):
            if lines[index].strip():
                lines[index] = "    " + lines[index]
        lines.insert(start, " " * indent + "else:\n")
    return "".join(lines)


def loop_literal_return_candidate(source, scopes, *, _tree=None):
    """Restore literal returns compiled as iterator disposal and a shared tail."""
    if not hasattr(ast, "unparse") or len(source) > 1024 * 1024:
        return None
    tree = _tree if _tree is not None else ast.parse(source)
    parents = _parents(tree)
    edits = []

    class FindBreaks(ast.NodeVisitor):
        def __init__(self):
            self.nodes = []

        def visit_Break(self, node):
            self.nodes.append(node)

        def skip(self, node):
            pass

        visit_For = visit_AsyncFor = visit_While = skip
        visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = skip

    for loop in ast.walk(tree):
        if (
            not isinstance(loop, ast.For)
            or not loop.orelse
            or _scope(loop, parents) not in scopes
        ):
            continue
        owner, field = parents[loop]
        suite = getattr(owner, field)
        position = suite.index(loop)
        if position + 1 != len(suite) - 1:
            continue
        tail = suite[position + 1]
        if (
            not isinstance(tail, ast.Return)
            or not isinstance(tail.value, ast.Tuple)
            or not all(isinstance(item, ast.Constant) for item in tail.value.elts)
        ):
            continue
        finder = FindBreaks()
        for stmt in loop.body:
            finder.visit(stmt)
        if finder.nodes:
            edits.append((loop, suite, tail, finder.nodes))
    if not edits or len(edits) > 8:
        return None
    # Preserve line boundaries in other expressions: recent compilers depend
    # on them when combining local loads and stores.
    lines = source.splitlines(keepends=True)
    for loop, _suite, tail, breaks in edits:
        row = loop.orelse[0].lineno - 2
        while row >= loop.body[-1].end_lineno and not lines[row].strip():
            row -= 1
        if row < loop.body[-1].end_lineno or lines[row].strip() != "else:":
            return None
        width = loop.orelse[0].col_offset - loop.col_offset
        terminal = ast.get_source_segment(source, tail)
        if width <= 0 or terminal is None or "\n" in terminal:
            return None
        lines[row] = "\n"
        for i in range(row + 1, loop.end_lineno):
            if lines[i].strip():
                if not lines[i].startswith(" " * width):
                    return None
                lines[i] = lines[i][width:]
        for statement in breaks:
            i = statement.lineno - 1
            if lines[i].strip() != "break":
                return None
            lines[i] = " " * statement.col_offset + terminal + "\n"
    return "".join(lines)
