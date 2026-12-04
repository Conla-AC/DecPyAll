"""Restore early function headers while preserving Python 1.x statement syntax."""

import io
import tokenize


def restore_early_parameters(source, code):
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        return source
    lines = source.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    scopes, pending, changes = [code], None, []
    for index, token in enumerate(tokens):
        if token.type == tokenize.INDENT:
            scopes.append(pending if pending is not None else scopes[-1])
            pending = None
        elif token.type == tokenize.DEDENT and len(scopes) > 1:
            scopes.pop()
        elif token.type == tokenize.NAME and token.string in {"def", "class"}:
            following = tokens[index + 1 :]
            if not following or following[0].type != tokenize.NAME:
                continue
            matches = [
                child
                for child in scopes[-1].co_consts
                if hasattr(child, "co_code") and child.co_name == following[0].string
            ]
            if len(matches) != 1:
                continue
            pending = child = matches[0]
            if token.string != "def" or child.co_argcount == 0 or child.co_flags & 4:
                continue
            if len(following) < 3 or following[1].string != "(":
                continue
            closing = next(
                (i for i, item in enumerate(following[2:], 2) if item.string == ")"),
                None,
            )
            if closing is None:
                continue
            params = following[2:closing]
            if any(
                item.type != tokenize.NAME and item.string != "," for item in params
            ):
                continue
            names = child.co_varnames[: child.co_argcount]
            if len(names) != child.co_argcount or any(
                type(name) is not str for name in names
            ):
                continue
            begin, end = following[1].end, following[closing].start
            changes.append(
                (
                    starts[begin[0] - 1] + begin[1],
                    starts[end[0] - 1] + end[1],
                    ", ".join(names),
                )
            )
        elif (
            token.type == tokenize.NAME
            and token.string == "return"
            and token.start[1] == 0
        ):
            row = token.start[0]
            if lines[row - 1].strip() == "return" and not "".join(lines[row:]).strip():
                changes.append((starts[row - 1], starts[row], ""))
    for begin, end, replacement in sorted(changes, reverse=True):
        source = source[:begin] + replacement + source[end:]
    return source
