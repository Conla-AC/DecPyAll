"""Reproduce the fixed whole-file corpus without executing fixture programs.

Run with a CPython 3.12.16 standard-library source directory and an explicitly
selected target compiler. Every target receives the same cataloged source bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

from pydecall import __version__
from pydecall.application.pipeline import decompile_many
from pydecall.core.errors import DecompilationError
from pydecall.frontend.pyc import MAX_INPUT_BYTES
from pydecall.validation.corpus import _COMPILE
from pydecall.validation.interpreters import probe_interpreter
from pydecall.validation.legacy_compiler import compile_legacy_source


def cataloged_sources(source_root):
    """Check every source before running any compiler; missing files are errors."""
    root = Path(source_root).resolve(strict=True)
    catalog_path = Path(__file__).resolve().parents[1] / "data/stdlib-fixtures.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    if catalog.get("schema") != 1 or len(catalog["files"]) != 50:
        raise DecompilationError("Unknown whole-file fixture catalog")
    result = {}
    for row in catalog["files"]:
        path = (root / row["name"]).resolve(strict=True)
        if root not in path.parents or row["name"] in result:
            raise DecompilationError("Invalid whole-file fixture path")
        data = path.read_bytes()
        if catalog.get("normalizations", {}).get(row["name"]) == "empty source":
            data = b""
        if hashlib.sha256(data).hexdigest() != row["source_sha256"]:
            raise DecompilationError(f"Whole-file source hash differs: {row['name']}")
        result[row["name"]] = data.decode("utf-8")
    return result


def validate_stdlib_corpus(source_root, compiler):
    """Record compilation, strict reconstruction and failure latency separately."""
    sources = cataloged_sources(source_root)
    identity = probe_interpreter(Path(compiler))
    version = identity.release[:2]
    records = []
    started = perf_counter()
    with tempfile.TemporaryDirectory() as directory:
        pending = {}
        for number, (name, source) in enumerate(sources.items()):
            row = {
                "name": name,
                "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
                "source_bytes": len(source.encode()),
            }
            records.append(row)
            try:
                if version <= (3, 8):
                    payload = compile_legacy_source(
                        identity.executable, version, source
                    )
                else:
                    run = subprocess.run(
                        [identity.executable, "-I", "-S", "-c", _COMPILE],
                        input=source.encode(),
                        capture_output=True,
                        timeout=30,
                        check=False,
                    )
                    if run.returncode:
                        raise DecompilationError(
                            "Fixture compilation failed: "
                            + run.stderr.decode(errors="replace")[-1200:]
                        )
                    payload = run.stdout
                if (
                    len(payload) > MAX_INPUT_BYTES
                    or payload[:4].hex() != identity.magic_hex
                ):
                    raise DecompilationError("Fixture size or compiler magic differs")
                path = Path(directory) / f"{number}.pyc"
                path.write_bytes(payload)
                pending[path] = row
                row.update(
                    compiled=True, input_sha256=hashlib.sha256(payload).hexdigest()
                )
            except (OSError, DecompilationError, subprocess.TimeoutExpired) as exc:
                row.update(compiled=False, verified=False, error=str(exc))
        compilation_seconds = perf_counter() - started
        started = previous = perf_counter()
        for item in decompile_many(pending, interpreter=identity.executable):
            finished = perf_counter()
            row = pending[item.path]
            row["elapsed_seconds"] = finished - previous
            previous = finished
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
        decompilation_seconds = perf_counter() - started
    return {
        "schema": 1,
        "project_version": __version__,
        "scope": "Fixed 50-file comparison including two empty fixtures; partial coverage.",
        "fixture_catalog": "data/stdlib-fixtures.json",
        "programs_executed": False,
        "full_language_verified": False,
        "failures_count_as_passes": False,
        "interpreter": identity.as_dict(),
        "total": len(records),
        "compiled": sum(row["compiled"] for row in records),
        "verified": sum(row["verified"] for row in records),
        "failed": sum(not row["verified"] for row in records),
        "compilation_seconds": compilation_seconds,
        "decompilation_seconds": decompilation_seconds,
        "files": records,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = validate_stdlib_corpus(args.source_root, args.python)
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        destination = args.output.resolve()
        root = args.source_root.resolve()
        if (
            destination == args.python.resolve()
            or destination == root
            or root in destination.parents
        ):
            parser.error("Report path collides with compiler or corpus source")
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
