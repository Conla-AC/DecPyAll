"""Structural f-string fragments; never evaluate interpolated expressions."""

import ast

from pydecall.core.compat import dataclass
from pydecall.core.errors import DecompilationError


@dataclass(frozen=True, slots=True)
class Conversion:
    source: str
    kind: int


@dataclass(frozen=True, slots=True)
class FormattedString:
    values: tuple

    def __str__(self):
        return ast.unparse(ast.JoinedStr(values=list(self.values)))


def string_parts(value):
    if isinstance(value, FormattedString):
        return value.values
    try:
        literal = ast.literal_eval(str(value))
    except (ValueError, SyntaxError) as exc:
        raise DecompilationError("Nonliteral f-string segment") from exc
    if type(literal) is not str:
        raise DecompilationError("F-string segment is not text")
    return (ast.Constant(value=literal),)


def format_value(value, kind=0, spec=None):
    if isinstance(value, Conversion):
        if kind:
            raise DecompilationError("Duplicate formatting conversion")
        kind, value = value.kind, value.source
    conversion = {0: -1, 1: ord("s"), 2: ord("r"), 3: ord("a")}.get(kind)
    if conversion is None:
        raise DecompilationError("Unknown formatting conversion")
    expression = ast.parse(str(value), mode="eval").body
    specification = (
        ast.JoinedStr(values=list(string_parts(spec))) if spec is not None else None
    )
    return FormattedString(
        (
            ast.FormattedValue(
                value=expression, conversion=conversion, format_spec=specification
            ),
        )
    )
