"""Read native PYC files without executing their contents."""

import importlib.util
import io
import marshal
import struct
import types
from pathlib import Path

from pydecall.core.errors import DecompilationError

MAX_INPUT_BYTES = 32 * 1024 * 1024


def load_pyc(path: Path) -> types.CodeType:
    """Validate the native PEP 552 header before unmarshalling."""
    with path.open("rb") as stream:
        data = stream.read(MAX_INPUT_BYTES + 1)
    return load_pyc_bytes(data)


def load_pyc_bytes(data: bytes) -> types.CodeType:
    """Parse the exact input bytes, shared by file and target-worker frontends."""
    if len(data) > MAX_INPUT_BYTES:
        raise DecompilationError("PYC exceeds 32 MiB limit")
    if len(data) < 16:
        raise DecompilationError("Truncated PYC header")
    if data[:4] != importlib.util.MAGIC_NUMBER:
        raise DecompilationError(
            "Foreign Python bytecode: no compatible backend available yet"
        )
    flags = struct.unpack_from("<I", data, 4)[0]
    if flags & ~3 or flags == 2:
        raise DecompilationError("Invalid PYC flags")
    try:
        payload = io.BytesIO(data[16:])
        code = marshal.load(payload)
    except (ValueError, TypeError, EOFError) as exc:
        raise DecompilationError("Invalid marshal payload") from exc
    if not isinstance(code, types.CodeType):
        raise DecompilationError("PYC payload is not a code object")
    if payload.read(1):
        raise DecompilationError("Trailing data after PYC code object")
    return code
