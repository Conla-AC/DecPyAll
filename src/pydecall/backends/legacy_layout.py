"""Bounded lexical layout candidates; target bytecode equality is mandatory."""

import ast
import copy
import io
import tokenize


def strip_compiler_returns(source):
    """Undo old frontends emitting the compiler's final return as a statement.

    Only a final bare return at the function suite's own indentation is removed.
    Branch returns, strings and expression returns remain intact. The caller
    still recompiles the entire module and compares its executable signature.
    """
    lines = source.splitlines(keepends=True)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        return source
    stack = []
    pending_function = False
    remove = set()
    ignored = {
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.COMMENT,
        tokenize.ENCODING,
        tokenize.ENDMARKER,
    }
    for item in tokens:
        if item.type == tokenize.NAME and item.string == "def":
            pending_function = True
        elif item.type == tokenize.INDENT:
            stack.append(
                {
                    "function": pending_function,
                    "indent": item.string,
                    "first": None,
                    "last": None,
                }
            )
            pending_function = False
        elif item.type == tokenize.DEDENT:
            if not stack:
                continue
            frame = stack.pop()
            row = frame["last"]
            if frame["function"] and row is not None:
                line = lines[row - 1]
                if line.rstrip() == frame["indent"] + "return":
                    if frame["first"] == row:
                        lines[row - 1] = frame["indent"] + "pass\n"
                    else:
                        remove.add(row - 1)
        elif item.type not in ignored:
            for frame in stack:
                if frame["first"] is None:
                    frame["first"] = item.start[0]
                frame["last"] = item.end[0]
    for row in remove:
        lines[row] = ""
    return "".join(lines)


def flatten_else_candidates(source, limit=16):
    """Breadth-first layout proposals, including nested else wrappers."""
    pending, seen, emitted = [source], {source}, 0
    for current in pending:
        for candidate in _flatten_else_once(current, limit):
            if candidate in seen:
                continue
            if emitted >= limit:
                return
            seen.add(candidate)
            pending.append(candidate)
            emitted += 1
            yield candidate


def _flatten_else_once(source, limit):
    """Remove one else wrapper without changing strings or expression text.

    Python 2's compiler may append an implicit return for an if/else form where
    the equivalent if/return plus following return has none. These are proposals,
    not accepted rewrites: the caller must compile and compare the entire code.
    Tokenization, unlike host AST parsing, accepts Python 2 literal syntax.
    """
    if limit < 1:
        return
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        return
    lines = source.splitlines(keepends=True)
    protected = set()
    for token in tokens:
        if token.type == tokenize.STRING:
            protected.update(range(token.start[0] + 1, token.end[0] + 1))
    count = 0
    for index, token in enumerate(tokens):
        if token.type != tokenize.NAME or token.string != "else":
            continue
        following = tokens[index + 1 : index + 4]
        if [item.type for item in following] != [
            tokenize.OP,
            tokenize.NEWLINE,
            tokenize.INDENT,
        ] or following[0].string != ":":
            continue
        row, column = token.start
        if lines[row - 1][:column].strip():
            continue
        indent = following[-1].string
        delta = len(indent) - column
        if delta <= 0 or "\t" in indent:
            continue
        depth, finish = 1, None
        for item in tokens[index + 4 :]:
            depth += (item.type == tokenize.INDENT) - (item.type == tokenize.DEDENT)
            if depth == 0:
                finish = item.start[0]
                break
        if finish is None:
            continue
        changed = list(lines)
        changed[row - 1] = ""
        for number in range(row + 1, finish):
            if number not in protected and changed[number - 1].startswith(" " * delta):
                changed[number - 1] = changed[number - 1][delta:]
        yield "".join(changed)
        count += 1
        if count >= limit:
            return


def insert_else_candidates(source, limit=16):
    """Restore an else discarded by a historical renderer after a return.

    The old compiler may keep a jump even when both arms return. A candidate
    is accepted only when its complete target bytecode matches the input.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return
    emitted = 0
    for owner in ast.walk(tree):
        for _, value in ast.iter_fields(owner):
            if not isinstance(value, list):
                continue
            for node in value[:-1]:
                if (
                    not isinstance(node, ast.If)
                    or node.orelse
                    or not node.body
                    or not isinstance(node.body[-1], (ast.Return, ast.Raise))
                ):
                    continue
                changed = copy.deepcopy(tree)
                for copied in ast.walk(changed):
                    for field, suite in ast.iter_fields(copied):
                        if isinstance(suite, list):
                            for position, statement in enumerate(suite):
                                if (
                                    isinstance(statement, ast.If)
                                    and statement.lineno == node.lineno
                                    and statement.col_offset == node.col_offset
                                ):
                                    statement.orelse = suite[position + 1 :]
                                    setattr(copied, field, suite[: position + 1])
                yield ast.unparse(changed) + "\n"
                emitted += 1
                if emitted >= limit:
                    return
