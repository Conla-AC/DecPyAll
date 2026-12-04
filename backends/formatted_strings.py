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
        if hasattr(ast, "unparse"):
            return ast.unparse(ast.JoinedStr(values=list(self.values)))
        for quote in ("'''", '"""', "'", '"'):
            candidate = "f" + quote + _legacy_fragments(self.values, quote) + quote
            try:
                ast.parse(candidate, mode="eval")
            except SyntaxError:
                continue
            return candidate
        raise DecompilationError("F-string expressions cannot use a legacy delimiter")


def _legacy_fragments(values, quote):
    parts = []
    for item in values:
        if isinstance(item, ast.Constant) and type(item.value) is str:
            text = item.value.encode("unicode_escape").decode("ascii")
            text = text.replace(quote[0], "\\" + quote[0])
            parts.append(text.replace("{", "{{").replace("}", "}}"))
        elif isinstance(item, ast.FormattedValue):
            source = getattr(item, "_pydecall_source", None)
            if not isinstance(source, str):
                raise DecompilationError("F-string expression source is unavailable")
            conversion = "" if item.conversion == -1 else "!" + chr(item.conversion)
            specification = (
                ":" + _legacy_fragments(item.format_spec.values, quote)
                if item.format_spec is not None
                else ""
            )
            parts.append("{(" + source + ")" + conversion + specification + "}")
        else:
            raise DecompilationError("Unknown f-string fragment")
    return "".join(parts)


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
    source = str(value)
    expression = ast.parse(source, mode="eval").body
    specification = (
        ast.JoinedStr(values=list(string_parts(spec))) if spec is not None else None
    )
    formatted = ast.FormattedValue(
        value=expression, conversion=conversion, format_spec=specification
    )
    formatted._pydecall_source = source
    return FormattedString((formatted,))
