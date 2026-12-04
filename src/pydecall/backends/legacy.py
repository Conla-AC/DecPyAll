"""Optional legacy backend with target-interpreter compile verification."""

import io
import os
from pathlib import Path

from pydecall.backends.legacy_render import render_legacy_source
from pydecall.core.errors import DecompilationError
from pydecall.validation.legacy_compiler import compile_legacy_source
from pydecall.validation.legacy_constants import legacy_constant_key


def _signature(code):
    constants = tuple(
        legacy_constant_key(value, _signature) for value in code.co_consts
    )
    return (
        code.co_code,
        constants,
        code.co_names,
        code.co_varnames,
        getattr(code, "co_freevars", ()),
        getattr(code, "co_cellvars", ()),
        code.co_flags,
        code.co_argcount,
        getattr(code, "co_kwonlyargcount", 0),
        getattr(code, "co_posonlyargcount", 0),
        getattr(code, "co_stacksize", None),
        code.co_name,
        code.co_nlocals,
        getattr(code, "co_qualname", None),
        getattr(code, "co_exceptiontable", b""),
    )


def decompile_legacy(path: Path) -> str:
    """Return source only after matching target-version executable structure."""
    try:
        from xdis.load import load_module, load_module_from_file_object
        from xdis.magics import by_magic
    except ImportError as exc:
        raise DecompilationError(
            "Foreign PYC: install PyDecAll[legacy] or configure a matchin"
            "g modern worker"
        ) from exc
    try:
        if path.stat().st_size > 32 * 1024 * 1024:
            raise DecompilationError("PYC exceeds 32 MiB limit")
        with path.open("rb") as stream:
            if stream.read(4) not in by_magic:
                raise DecompilationError("Foreign or unknown Python bytecode magic")
        loaded = load_module(str(path))
        version, original = loaded[0][:2], loaded[3]
        if not (
            (1, 0) <= version <= (1, 6)
            or version[0] == 2
            or (3, 0) <= version <= (3, 8)
        ):
            raise DecompilationError(f"No legacy backend for Python {version}")
        if loaded[4]:
            raise DecompilationError("PyPy verification is not implemented")
        key = f"PYDECALL_PYTHON_{version[0]}_{version[1]}"
        interpreter = os.environ.get(key)
        if not interpreter:
            raise DecompilationError(f"Set {key} to a matching interpreter")
        original_signature = _signature(original)
        source = render_legacy_source(
            original,
            version,
            timestamp=loaded[1],
            magic_int=loaded[2],
            source_size=loaded[5],
        )
        if _signature(original) != original_signature:
            raise DecompilationError("Legacy renderer changed the original code object")
        # Some legacy module grammars emit the implicit module return as source.
        # Strip only a final, unindented bare return; recompilation remains mandatory.
        if source.endswith("\nreturn\n"):
            source = source[:-7]
        payload = compile_legacy_source(interpreter, version, source)
        rebuilt_info = load_module_from_file_object(io.BytesIO(payload))
        if rebuilt_info[0][:2] != version:
            raise DecompilationError("Configured interpreter version mismatch")
        if original_signature != _signature(rebuilt_info[3]):
            from pydecall.backends.legacy_layout import flatten_else_candidates

            for candidate in flatten_else_candidates(source):
                try:
                    payload = compile_legacy_source(interpreter, version, candidate)
                except DecompilationError:
                    continue
                candidate_info = load_module_from_file_object(io.BytesIO(payload))
                if candidate_info[0][
                    :2
                ] == version and original_signature == _signature(candidate_info[3]):
                    return candidate
            raise DecompilationError("Legacy recompilation mismatch; source withheld")
        return source
    except DecompilationError:
        raise
    except Exception as exc:
        raise DecompilationError(f"Legacy backend failed: {exc}") from exc
