"""Explicit interpreter provenance, including patch releases and binary hashes."""

import ast
import hashlib
import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from pydecall.core.errors import DecompilationError

_PROBE = """import binascii,json,sys
try:
    import importlib.util as util
    magic = util.MAGIC_NUMBER
except (ImportError, AttributeError):
    import imp
    magic = imp.get_magic()
print(json.dumps({'release': list(sys.version_info[:3]), 'build': sys.version,
                  'magic_hex': binascii.hexlify(magic).decode('ascii')}))
"""

_EARLY_PROBE = """import sys
print(repr(sys.version))
try:
    magic=''
    if sys.version[:3] != '1.0' and sys.version[:3] != '1.1':
        import imp
        magic=imp.get_magic()
except:
    magic=''
for c in magic:
    sys.stdout.write('%02x' % ord(c))
print('')
"""


def _early_identity(executable):
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("PYTHON")
    }
    run = subprocess.run(
        [str(executable), "-c", _EARLY_PROBE],
        capture_output=True,
        timeout=15,
        check=False,
        env=environment,
    )
    if run.returncode:
        raise DecompilationError("Interpreter provenance probe failed")
    lines = run.stdout.decode("ascii").splitlines()
    if len(lines) != 2:
        raise ValueError("Invalid historical interpreter response")
    build = ast.literal_eval(lines[0])
    if type(build) is not str:
        raise ValueError("Invalid historical interpreter build")
    match = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", build)
    if match is None:
        raise ValueError("Invalid historical interpreter version")
    release = tuple(int(value or "0") for value in match.groups())
    magic = lines[1]
    if not magic and release[:2] in {(1, 0), (1, 1)}:
        # Official import.c values; these releases have no imp.get_magic.
        magic = {(1, 0): "02999900", (1, 1): "03999900"}[release[:2]]
    return {"release": list(release), "build": build, "magic_hex": magic}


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
        payload = (
            _early_identity(executable) if run.returncode else json.loads(run.stdout)
        )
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
            tuple(release),
            payload["build"],
            magic,
            str(executable),
            digest,
        )
    except DecompilationError:
        raise
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
        raise DecompilationError(
            f"Cannot establish interpreter provenance: {exc}"
        ) from exc
