"""Dispatch foreign bytecode to explicitly configured, matching interpreters."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from functools import lru_cache
from pathlib import Path

from pydecall.core.compat import dataclass
from pydecall.core.errors import DecompilationError
from pydecall.frontend.headers import inspect_header
from pydecall.frontend.pyc import MAX_INPUT_BYTES
from pydecall.validation.interpreters import probe_interpreter
from pydecall.validation.worker_protocol import checked_response


@dataclass(frozen=True, slots=True)
class WorkerResult:
    source: str
    verification_interpreter: tuple[int, int, int]


@lru_cache(maxsize=32)
def _identity(path: str, mtime: int, ctime: int, size: int):
    # Stat-keyed cache avoids an extra interpreter process for every input file.
    return probe_interpreter(Path(path))


def decompile_with_worker(path: Path, *, pool=None) -> WorkerResult | None:
    """Return None if no explicitly configured interpreter matches the PYC magic.

    Matching magic selects an interpreter, not the original input's patch release.
    The reported full release describes the interpreter that verified the result.
    """
    with path.open("rb") as stream:
        data = stream.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise DecompilationError("PYC exceeds 32 MiB limit")
    header = inspect_header(data)
    configured = [
        (version, os.environ[f"PYDECALL_PYTHON_{version[0]}_{version[1]}"])
        for version in header.versions
        if (3, 8) <= version <= (3, 15)
        and os.environ.get(f"PYDECALL_PYTHON_{version[0]}_{version[1]}")
    ]
    for version, executable in configured:
        try:
            resolved = Path(executable).resolve(strict=True)
            stat = resolved.stat()
            identity = _identity(
                str(resolved), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
            )
            if identity.release[:2] != version:
                raise DecompilationError(
                    f"Configured Python {version} interpreter version mismatch"
                )
            if identity.magic_hex != data[:4].hex():
                continue
            digest = hashlib.sha256(data).hexdigest()
            request = {
                "schema": 1,
                "pyc_base64": base64.b64encode(data).decode("ascii"),
                "input_sha256": digest,
            }
            if pool is not None:
                response = pool.call(resolved, request)
                if isinstance(response, dict) and response.get("verified") is False:
                    detail = response.get("error", "unknown error")
                    raise DecompilationError(f"Target worker rejected input: {detail}")
                source = checked_response(
                    response,
                    digest=digest,
                    magic=identity.magic_hex,
                    release=identity.release,
                )
                return WorkerResult(source, identity.release)
            bootstrap = (
                "import sys; sys.path.insert(0,sys.argv[1]); "
                "from pydecall.interfaces.worker import main; raise SystemExit(main())"
            )
            run = subprocess.run(
                [
                    str(resolved),
                    "-I",
                    "-S",
                    "-c",
                    bootstrap,
                    str(Path(__file__).resolve().parents[2]),
                ],
                input=json.dumps(request).encode("ascii"),
                capture_output=True,
                timeout=30,
                check=False,
            )
            if run.returncode:
                detail = run.stderr.decode("utf-8", errors="replace")[:1000].strip()
                raise DecompilationError(f"Target worker failed: {detail}")
            response = json.loads(run.stdout)
            source = checked_response(
                response,
                digest=digest,
                magic=identity.magic_hex,
                release=identity.release,
            )
            return WorkerResult(source, identity.release)
        except DecompilationError:
            raise
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            subprocess.TimeoutExpired,
        ) as exc:
            raise DecompilationError(f"Target worker unavailable: {exc}") from exc
    return None
