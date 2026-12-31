"""Compile-only validation: recovered programs are never executed."""

from __future__ import annotations

import ast
import struct
import sys
import types

from pydecall.core.compat import zip
from pydecall.core.errors import DecompilationError


def constant_key(value):
    """Preserve constant types and IEEE-754 bits instead of lossy repr strings."""
    if isinstance(value, types.CodeType):
        return ("code", fingerprint(value))
    kind = type(value)
    if kind in {type(None), bool, int, str, bytes, type(Ellipsis)}:
        return (kind.__name__, value)
    if kind is float:
        return ("float", struct.pack(">d", value))
    if kind is complex:
        return ("complex", struct.pack(">dd", value.real, value.imag))
    if kind is tuple:
        return ("tuple", tuple(constant_key(item) for item in value))
    if kind is slice:
        return (
            "slice",
            tuple(constant_key(item) for item in (value.start, value.stop, value.step)),
        )
    if kind is frozenset:
        return ("frozenset", frozenset(constant_key(item) for item in value))
    raise DecompilationError(f"Cannot verify constant type {kind.__name__}")


def fingerprint(code: types.CodeType) -> tuple:
    """Compare executable structure, ignoring filenames and source locations."""
    constants = tuple(constant_key(item) for item in code.co_consts)
    return (
        code.co_code,
        constants,
        code.co_names,
        code.co_varnames,
        code.co_freevars,
        code.co_cellvars,
        code.co_flags,
        code.co_argcount,
        code.co_posonlyargcount,
        code.co_kwonlyargcount,
        code.co_stacksize,
        getattr(code, "co_exceptiontable", b""),
        code.co_name,
        getattr(code, "co_qualname", None),
        code.co_nlocals,
    )


def verify(original: types.CodeType, source: str) -> bool:
    """Require matching executable code, not merely syntactically valid output."""
    rebuilt = compile(source, original.co_filename, "exec", dont_inherit=True)
    return fingerprint(original) == fingerprint(rebuilt)


def verified_source(original: types.CodeType, source: str) -> str | None:
    """Repair bounded source layouts only after an exact mismatch."""
    rebuilt = compile(source, original.co_filename, "exec", dont_inherit=True)
    expected = fingerprint(original)
    if expected == fingerprint(rebuilt):
        return source
    from pydecall.validation.source_candidates import (
        exception_return_candidates,
        hoisted_return_candidates,
        implicit_empty_star_candidate,
        implicit_return_candidate,
        joined_with_candidate,
        loop_literal_return_candidate,
        terminal_continue_candidate,
        terminal_handler_else_candidates,
    )

    tested = {source}
    parsed = {}

    def tree_for(text):
        # Local to one verification: retain at most four bounded, read-only ASTs.
        # Candidate variants have separate keys; no tree survives the request.
        if len(text) > 1024 * 1024:
            return None
        if text not in parsed:
            tree = ast.parse(text)
            if len(parsed) < 4:
                parsed[text] = tree
            return tree
        return parsed[text]

    def matches(candidate):
        if candidate in tested:
            return False
        tested.add(candidate)
        built = compile(candidate, original.co_filename, "exec", dont_inherit=True)
        return expected == fingerprint(built)

    if sys.version_info[:2] >= (3, 12):
        from pydecall.validation.source_candidates import folded_power_candidates

        for candidate in folded_power_candidates(
            original, source, _tree=tree_for(source)
        ):
            try:
                if matches(candidate):
                    return candidate
            except (SyntaxError, ValueError):
                continue

    continued = terminal_continue_candidate(source, _tree=tree_for(source))
    if continued is not None and matches(continued):
        return continued

    def mismatched_scopes(first, second):
        left = [value for value in first.co_consts if isinstance(value, types.CodeType)]
        right = [
            value for value in second.co_consts if isinstance(value, types.CodeType)
        ]
        scopes = set()
        if len(left) == len(right):
            for a, b in zip(left, right, strict=True):
                if a.co_name == b.co_name and fingerprint(a) != fingerprint(b):
                    scopes.update(mismatched_scopes(a, b))
        return scopes or {first.co_name}

    scopes = mismatched_scopes(original, rebuilt)
    from pydecall.validation.source_candidates import constant_loop_break_candidate

    loop_breaks = constant_loop_break_candidate(source, scopes, _tree=tree_for(source))
    if loop_breaks is not None:
        try:
            if sys.version_info[:2] >= (3, 13):
                from pydecall.backends.class_regions import align_class_lines

                loop_breaks = align_class_lines(loop_breaks, original)
            if matches(loop_breaks):
                return loop_breaks
        except (DecompilationError, SyntaxError, ValueError):
            pass
    empty_star = implicit_empty_star_candidate(source, scopes, _tree=tree_for(source))
    if empty_star is not None and matches(empty_star):
        return empty_star
    joined = joined_with_candidate(
        empty_star or source, scopes, _tree=tree_for(empty_star or source)
    )
    if joined is not None and matches(joined):
        return joined
    implicit = implicit_return_candidate(source, scopes, _tree=tree_for(source))
    if implicit is not None and matches(implicit):
        return implicit
    if implicit is not None and sys.version_info[:2] >= (3, 12):
        for candidate in folded_power_candidates(
            original, implicit, _tree=tree_for(implicit)
        ):
            try:
                if matches(candidate):
                    return candidate
            except (SyntaxError, ValueError):
                continue

    def candidates():
        # Generate candidates as they are checked. Large files must not pay for
        # every deep AST copy before the first candidate is accepted or rejected.
        yield from hoisted_return_candidates(source, scopes, _tree=tree_for(source))
        for base in (
            [source]
            + ([continued] if continued is not None else [])
            + ([implicit] if implicit is not None else [])
        ):
            yield from exception_return_candidates(base, scopes, _tree=tree_for(base))
            yield from terminal_handler_else_candidates(
                base, scopes, _tree=tree_for(base)
            )

    for candidate in candidates():
        if sys.version_info[:2] >= (3, 13):
            from pydecall.backends.class_regions import align_class_lines

            candidate = align_class_lines(candidate, original)
        try:
            if matches(candidate):
                return candidate
        except (SyntaxError, ValueError):
            continue
    loop_returns = loop_literal_return_candidate(source, scopes, _tree=tree_for(source))
    if loop_returns is not None:
        try:
            if sys.version_info[:2] >= (3, 13):
                from pydecall.backends.class_regions import align_class_lines

                loop_returns = align_class_lines(loop_returns, original)
            if matches(loop_returns):
                return loop_returns
        except (DecompilationError, SyntaxError, ValueError):
            pass
    if sys.version_info[:2] >= (3, 12):
        return None
    from pydecall.backends.legacy_layout import flatten_else_candidates

    for base in [source] + ([continued] if continued is not None else []):
        for candidate in flatten_else_candidates(base):
            try:
                if matches(candidate):
                    return candidate
            except (SyntaxError, ValueError):
                continue
    return None
