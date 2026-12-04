"""Explicit interpreter provenance, including patch releases and binary hashes."""

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from pydecall.core.errors import DecompilationError

_PROBE = """import binascii,json,sys
try:
    import importlib.util as util
    magic = util.MAGIC_NUMBER
except ImportError:
    import imp
    magic = imp.get_magic()
print(json.dumps({'release': list(sys.version_info[:3]), 'build': sys.version,
                  'magic_hex': binascii.hexlify(magic).decode('ascii')}))
"""


@dataclass(frozen=True, slots=True)
class InterpreterIdentity:
    release: tuple[int, int, int]
    build: str
    magic_hex: str
    executable: str
    executable_sha256: str

    def as_dict(self) -> dict:
        return asdict(self)


def probe_interpreter(executable: Path) -> InterpreterIdentity:
    """Inspect an explicitly selected interpreter, not the source version of a PYC.

    A matching magic number is not proof that an arbitrary PYC came from this
    interpreter or patch release. This identity only establishes fixture provenance.
    """
    executable = executable.resolve(strict=True)
    with executable.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    try:
        run = subprocess.run(
            [str(executable), "-E", "-S", "-c", _PROBE],
            capture_output=True,
            timeout=15,
            check=False,
        )
        if run.returncode:
            raise DecompilationError("Interpreter provenance probe failed")
        payload = json.loads(run.stdout)
        release = payload["release"]
        magic = payload["magic_hex"]
        if (
            not isinstance(release, list)
            or len(release) != 3
            or any(type(item) is not int or item < 0 for item in release)
            or not isinstance(magic, str)
            or len(magic) != 8
            or len(bytes.fromhex(magic)) != 4
            or not isinstance(payload["build"], str)
        ):
            raise ValueError("Invalid version identity response")
        return InterpreterIdentity(
            tuple(release), payload["build"], magic, str(executable), digest
        )
    except DecompilationError:
        raise
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
        raise DecompilationError(
            f"Cannot establish interpreter provenance: {exc}"
        ) from exc
