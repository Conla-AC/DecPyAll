"""Dependency-free PYC identification; magic never proves a patch release."""

from __future__ import annotations

import json
import struct
from dataclasses import asdict, dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path

from pydecall.core.errors import DecompilationError
from pydecall.frontend.pyc import MAX_INPUT_BYTES


@cache
def _magics():
    return json.loads(
        files("pydecall").joinpath("data/magics.json").read_text("utf-8")
    )["magics"]


@dataclass(frozen=True, slots=True)
class PycHeader:
    magic_hex: str
    versions: tuple[tuple[int, int], ...]
    header_size: int
    invalidation: str
    flags: int | None = None

    def as_dict(self):
        return asdict(self)


def inspect_header(data: bytes) -> PycHeader:
    if len(data) > MAX_INPUT_BYTES:
        raise DecompilationError("PYC exceeds 32 MiB limit")
    if len(data) < 8:
        raise DecompilationError("Truncated PYC header")
    magic = data[:4].hex()
    record = _magics().get(magic)
    if record is None:
        raise DecompilationError(f"Foreign or unknown CPython PYC magic: {magic}")
    versions = tuple(tuple(v) for v in record["versions"])
    sizes = {16 if v >= (3, 7) else 12 if v >= (3, 3) else 8 for v in versions}
    if len(sizes) != 1:
        raise DecompilationError("Ambiguous PYC header layout")
    size = sizes.pop()
    if len(data) < size:
        raise DecompilationError("Truncated PYC header")
    flags = None
    invalidation = "timestamp"
    if size == 16:
        flags = struct.unpack_from("<I", data, 4)[0]
        if flags & ~3 or flags == 2:
            raise DecompilationError("Invalid PYC flags")
        if flags & 1:
            invalidation = "checked-hash" if flags & 2 else "unchecked-hash"
    return PycHeader(magic, versions, size, invalidation, flags)


def inspect_pyc(path: Path) -> PycHeader:
    with Path(path).open("rb") as stream:
        return inspect_header(stream.read(MAX_INPUT_BYTES + 1))


def compatibility():
    """Describe available routes, rather than claiming complete language support."""
    records = []
    for major, maximum in ((1, 6), (2, 7), (3, 15)):
        for minor in range(maximum + 1):
            version = (major, minor)
            route = "legacy" if version < (3, 8) else "planned"
            if (3, 8) <= version <= (3, 15):
                route = "native-worker"
            records.append(
                {
                    "version": f"{major}.{minor}",
                    "route": route,
                    "full_language_verified": False,
                    "interpreter_variable": f"PYDECALL_PYTHON_{major}_{minor}",
                }
            )
    return records
