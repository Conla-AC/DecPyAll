"""Replace generated docstring tokens using the original lexical code scopes."""

import io
import tokenize
from collections import defaultdict, deque

from pydecall.core.errors import DecompilationError


def restore_docstring_literals(source, code, literal_types):
    buckets = defaultdict(deque)

    def collect(current, path):
        for value in current.co_consts:
            if hasattr(value, "co_code"):
                child = path + (value.co_name,)
                buckets[child].append(value)
                collect(value, child)

    collect(code, ())
    scopes = [{"path": (), "code": code, "indent": -1, "first": True}]
    header = None
    replacements = []
    starts = [0]
    # Tokenizer rows use LF, not all Unicode line-separator characters.
    starts.extend(
        index + 1 for index, character in enumerate(source) if character == "\n"
    )
    ignored = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.ENCODING}
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in ignored or token.type == tokenize.INDENT:
            continue
        if token.type == tokenize.DEDENT:
            while len(scopes) > 1 and scopes[-1]["indent"] >= token.start[1]:
                scopes.pop()
            continue
        if header is not None:
            if header["name"] is None and token.type == tokenize.NAME:
                header["name"] = token.string
            elif token.string in {"(", "[", "{"}:
                header["depth"] += 1
            elif token.string in {")", "]", "}"}:
                header["depth"] -= 1
            elif token.string == ":" and header["depth"] == 0:
                path = header["parent"] + (header["name"],)
                if not buckets[path]:
                    raise DecompilationError("Cannot map generated legacy code scope")
                scopes.append(
                    {
                        "path": path,
                        "code": buckets[path].popleft(),
                        "indent": header["indent"],
                        "first": True,
                    }
                )
                header = None
            continue
        scope = scopes[-1]
        if scope["first"]:
            scope["first"] = False
            constants = scope["code"].co_consts
            if (
                token.type == tokenize.STRING
                and constants
                and isinstance(constants[0], literal_types)
            ):
                begin = starts[token.start[0] - 1] + token.start[1]
                end = starts[token.end[0] - 1] + token.end[1]
                replacements.append((begin, end, repr(constants[0])))
        if token.type == tokenize.NAME and token.string in {"def", "class"}:
            header = {
                "name": None,
                "parent": scope["path"],
                "indent": token.start[1],
                "depth": 0,
            }
    if header is not None:
        raise DecompilationError("Unclosed generated legacy code header")
    for begin, end, literal in reversed(replacements):
        source = source[:begin] + literal + source[end:]
    return source
