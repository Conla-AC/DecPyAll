"""Optional legacy backend with target-interpreter compile verification."""

import os
from itertools import chain
from pathlib import Path

from pydecall.backends.legacy_render import render_legacy_source
from pydecall.core.errors import DecompilationError
from pydecall.core.legacy_dependencies import ensure_legacy_dependencies
from pydecall.frontend.legacy_marshal import load_legacy_bytes
from pydecall.validation.legacy_compiler import compile_legacy_source
from pydecall.validation.legacy_constants import legacy_constant_key


def _executable_bytes(code, version):
    """Keep early SET_LINENO instructions, excluding only their debug locations."""
    data = code.encode("latin-1") if isinstance(code, str) else bytes(code)
    if version is None or version > (2, 2):
        return data
    result = bytearray(data)
    offset = 0
    while offset < len(result):
        opcode = result[offset]
        width = 3 if opcode >= 90 else 1
        if offset + width > len(result):
            raise DecompilationError("Truncated historical instruction")
        if opcode == 127:
            result[offset + 1 : offset + 3] = b"\x00\x00"
        offset += width
    return bytes(result)


def _signature(code, version=None):
    constants = tuple(
        legacy_constant_key(value, lambda child: _signature(child, version))
        for value in code.co_consts
    )
    return (
        _executable_bytes(code.co_code, version),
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


def _is_cpython(info):
    implementation = info[4]
    return implementation is False or getattr(implementation, "name", None) == "CPython"


def decompile_legacy(path: Path, *, interpreter=None, with_identity=False):
    """Return source only after matching target-version executable structure."""
    try:
        ensure_legacy_dependencies()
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
        loaded = load_legacy_bytes(path.read_bytes())
        version, original = loaded[0][:2], loaded[3]
        if not (
            (1, 0) <= version <= (1, 6)
            or version[0] == 2
            or (3, 0) <= version <= (3, 8)
        ):
            raise DecompilationError(f"No legacy backend for Python {version}")
        if not _is_cpython(loaded):
            raise DecompilationError("Only CPython legacy verification is implemented")
        versions = [(1, 1), (1, 2)] if loaded[2] == 39171 else [version]
        key = f"PYDECALL_PYTHON_{version[0]}_{version[1]}"
        if interpreter is None:
            for selected in versions:
                selected_key = f"PYDECALL_PYTHON_{selected[0]}_{selected[1]}"
                if os.environ.get(selected_key):
                    version, key = selected, selected_key
                    interpreter = os.environ[key]
                    break
        if not interpreter:
            raise DecompilationError(f"Set {key} to a matching interpreter")
        from pydecall.backends.modern import _identity

        resolved = Path(interpreter).resolve(strict=True)
        stat = resolved.stat()
        identity = _identity(
            str(resolved), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
        )
        if identity.release[:2] not in versions:
            raise DecompilationError("Explicit legacy interpreter version mismatch")
        with path.open("rb") as stream:
            if stream.read(4).hex() != identity.magic_hex:
                raise DecompilationError("Explicit legacy interpreter magic mismatch")
        version = identity.release[:2]
        interpreter = identity.executable

        def published(source):
            return (source, identity.release) if with_identity else source

        original_immutable = _signature(original)
        original_signature = _signature(original, version)
        source = render_legacy_source(
            original,
            version,
            timestamp=loaded[1],
            magic_int=loaded[2],
            source_size=loaded[5],
        )
        if _signature(original) != original_immutable:
            raise DecompilationError("Legacy renderer changed the original code object")
        # Some legacy module grammars emit the implicit module return as source.
        # Strip only a final, unindented bare return; recompilation remains mandatory.
        if source.endswith("\nreturn\n"):
            source = source[:-7]
        payload = compile_legacy_source(interpreter, version, source)
        rebuilt_info = load_legacy_bytes(payload)
        if (
            rebuilt_info[0][:2] not in versions
            or rebuilt_info[2] != loaded[2]
            or not _is_cpython(rebuilt_info)
        ):
            raise DecompilationError(
                "Configured interpreter version/implementation mismatch"
            )
        if original_signature != _signature(rebuilt_info[3], version):
            from pydecall.backends.legacy_layout import (
                disjunction_guard_candidates,
                flatten_else_candidates,
                global_placement_candidates,
                guarded_loop_candidates,
                insert_else_candidates,
            )

            proposals = chain(
                guarded_loop_candidates(source) if version <= (3, 7) else (),
                disjunction_guard_candidates(source) if version == (3, 0) else (),
                global_placement_candidates(source) if version <= (2, 2) else (),
                flatten_else_candidates(source),
                insert_else_candidates(source) if version[0] == 3 else (),
            )
            for candidate in proposals:
                try:
                    payload = compile_legacy_source(interpreter, version, candidate)
                except DecompilationError:
                    continue
                candidate_info = load_legacy_bytes(payload)
                if (
                    candidate_info[0][:2] in versions
                    and candidate_info[2] == loaded[2]
                    and _is_cpython(candidate_info)
                    and original_signature == _signature(candidate_info[3], version)
                ):
                    return published(candidate)
            raise DecompilationError("Legacy recompilation mismatch; source withheld")
        return published(source)
    except DecompilationError:
        raise
    except Exception as exc:
        raise DecompilationError(f"Legacy backend failed: {exc}") from exc
