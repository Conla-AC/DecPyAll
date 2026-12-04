"""Bounded lexical layout candidates; target bytecode equality is mandatory."""

import io
import tokenize


def flatten_else_candidates(source, limit=16):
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
