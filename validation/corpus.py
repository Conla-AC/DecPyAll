"""Reproducible target-compiler smoke checks for a source-only checkout."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter

from pydecall import __version__
from pydecall.application.pipeline import decompile_many
from pydecall.core.errors import DecompilationError
from pydecall.frontend.pyc import MAX_INPUT_BYTES
from pydecall.validation.interpreters import probe_interpreter
from pydecall.validation.legacy_compiler import compile_legacy_source

_COMPILE = (
    "import importlib.util,marshal,sys; "
    "code=compile(sys.stdin.read(),'fixture.py','exec',dont_inherit=True); "
    "sys.stdout.buffer.write(importlib.util.MAGIC_NUMBER+bytes(12)+marshal.dumps(code))"
)


def smoke_sources(version):
    """Return actual target source and exclusions; excluded cases aren't passes."""
    path = Path(__file__).resolve().parents[1] / "data/smoke-fixtures.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    if catalog.get("schema") != 1:
        raise DecompilationError("Unknown smoke fixture catalog")
    sources = dict(catalog["base"])
    if version < (2, 0):
        sources = {
            name: source.replace("n -= 1", "n = n - 1").replace("y += x", "y = y + x")
            for name, source in sources.items()
        }
    if version < (2, 5):
        sources["mixed"] = (
            "def f(x):\n    try:\n        try:\n            y = 1 / x\n"
            "        except ZeroDivisionError:\n            y = 0\n"
            "    finally:\n        print(x)\n    return y\n"
        )
    excluded = list(catalog["modern"]) if version < (3, 8) else []
    if not excluded:
        sources.update(catalog["modern"])
    return sources, excluded


def validate_corpus(compiler: Path, *, fixtures: dict[str, str] | None = None):
    """Compile fixture programs and verify reconstruction without executing them."""
    identity = probe_interpreter(Path(compiler))
    version = identity.release[:2]
    sources, excluded = smoke_sources(version) if fixtures is None else (fixtures, [])
    if not 1 <= len(sources) <= 128 or any(
        type(name) is not str or type(source) is not str or len(source.encode()) > 65536
        for name, source in sources.items()
    ):
        raise DecompilationError("Invalid or excessive validation fixture collection")
    records = []
    compilation_started = perf_counter()
    with tempfile.TemporaryDirectory() as directory:
        pending = {}
        for number, (name, source) in enumerate(sources.items()):
            row = {
                "name": name,
                "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
            }
            records.append(row)
            try:
                if version <= (3, 8):
                    payload = compile_legacy_source(
                        identity.executable, version, source
                    )
                else:
                    process = subprocess.run(
                        [identity.executable, "-I", "-S", "-c", _COMPILE],
                        input=source.encode(),
                        capture_output=True,
                        timeout=30,
                    )
                    if process.returncode:
                        raise DecompilationError(
                            "Fixture compilation failed: "
                            + process.stderr.decode(errors="replace")[-1200:]
                        )
                    payload = process.stdout
                if (
                    len(payload) > MAX_INPUT_BYTES
                    or payload[:4].hex() != identity.magic_hex
                ):
                    raise DecompilationError(
                        "Fixture payload size or compiler magic mismatch"
                    )
                path = Path(directory) / f"{number}.pyc"
                path.write_bytes(payload)
                row.update(
                    compiled=True, input_sha256=hashlib.sha256(payload).hexdigest()
                )
                pending[path] = row
            except (OSError, DecompilationError, subprocess.TimeoutExpired) as exc:
                row.update(compiled=False, verified=False, error=str(exc))
        compilation_seconds = perf_counter() - compilation_started
        started = perf_counter()
        for item in decompile_many(pending, interpreter=identity.executable):
            row = pending[item.path]
            result = item.result
            if result is None:
                row.update(verified=False, error=item.error)
            elif (
                not result.verified
                or result.verification_interpreter != identity.release
            ):
                row.update(
                    verified=False, error="Verifier differs from fixture compiler"
                )
            else:
                row.update(
                    verified=True,
                    backend=result.backend,
                    verification_interpreter=result.verification_interpreter,
                    recovered_sha256=hashlib.sha256(result.source.encode()).hexdigest(),
                )
        seconds = perf_counter() - started
    return {
        "schema": 1,
        "project_version": __version__,
        "scope": "Listed smoke fixtures and exact compiler only; partial coverage.",
        "programs_executed": False,
        "full_language_verified": False,
        "interpreter": identity.as_dict(),
        "total": len(records),
        "compiled": sum(row["compiled"] for row in records),
        "verified": sum(row["verified"] for row in records),
        "failed": sum(not row["verified"] for row in records),
        "excluded": excluded,
        "exclusions_count_as_passes": False,
        "compilation_seconds": compilation_seconds,
        "decompilation_seconds": seconds,
        "files": records,
    }
