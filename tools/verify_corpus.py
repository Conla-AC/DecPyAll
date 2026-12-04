"""Compile a reproducible corpus and measure verified batch recovery.

Fixture programs are compiled, never executed. Failed compilation and rejected
decompilation are reported separately and never counted as verified support.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import tokenize
from pathlib import Path
from time import perf_counter

from benchmark import CORPUS

from pydecall import __version__
from pydecall.application.pipeline import decompile_many
from pydecall.core.errors import DecompilationError
from pydecall.validation.interpreters import probe_interpreter
from pydecall.validation.legacy_compiler import compile_legacy_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path(sys.executable))
    parser.add_argument("--source-dir", type=Path)
    parser.add_argument("--max-files", type=int, default=50)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.max_files < 1:
        parser.error("max-files must be positive")
    identity = probe_interpreter(args.compiler)
    version = identity.release[:2]
    os.environ[f"PYDECALL_PYTHON_{version[0]}_{version[1]}"] = identity.executable
    corpus = list(CORPUS.items())
    if args.source_dir:
        corpus = []
        for path in sorted(args.source_dir.rglob("*.py"))[: args.max_files]:
            if path.stat().st_size > 1024 * 1024:
                parser.error(f"Source exceeds 1 MiB: {path.name}")
            with tokenize.open(path) as stream:
                corpus.append(
                    (path.relative_to(args.source_dir).as_posix(), stream.read())
                )
    if not corpus:
        parser.error("Source directory has no Python files")
    records = []
    compile_started = perf_counter()
    with tempfile.TemporaryDirectory() as directory:
        paths = []
        for number, (name, source) in enumerate(corpus):
            record = {
                "name": name,
                "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
            }
            path = Path(directory) / f"{number}.pyc"
            try:
                if version <= (3, 8):
                    data = compile_legacy_source(identity.executable, version, source)
                    path.write_bytes(data)
                else:
                    script = (
                        "import importlib.util,marshal,sys; "
                        "code=compile(sys.stdin.read(),'fixture.py','exec',"
                        "dont_inherit=True); "
                        "open(sys.argv[1],'wb').write(importlib.util.MAGIC_NUMBER"
                        "+bytes(12)+marshal.dumps(code))"
                    )
                    run = subprocess.run(
                        [identity.executable, "-I", "-S", "-c", script, str(path)],
                        input=source.encode(),
                        capture_output=True,
                        timeout=30,
                    )
                    if run.returncode:
                        raise ValueError(run.stderr.decode(errors="replace")[-2000:])
                record["input_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                record["compiled"] = True
                paths.append(path)
            except (
                OSError,
                ValueError,
                DecompilationError,
                subprocess.TimeoutExpired,
            ) as exc:
                record.update(compiled=False, verified=False, error=str(exc))
            records.append(record)
        compilation_seconds = perf_counter() - compile_started
        started = perf_counter()
        by_path = {
            path: record
            for path, record in zip(
                paths,
                (record for record in records if record["compiled"]),
                strict=True,
            )
        }
        for item in decompile_many(paths):
            record = by_path[item.path]
            if item.result is None:
                record.update(verified=False, error=item.error)
            else:
                record.update(
                    verified=True,
                    backend=item.result.backend,
                    elapsed_seconds=item.result.elapsed_seconds,
                    recovered_sha256=hashlib.sha256(
                        item.result.source.encode()
                    ).hexdigest(),
                )
        elapsed = perf_counter() - started
    report = {
        "schema": 1,
        "project_version": __version__,
        "interpreter": identity.as_dict(),
        "scope": "exact listed fixtures; not complete version or language support",
        "programs_executed": False,
        "total": len(records),
        "compiled": sum(r["compiled"] for r in records),
        "verified": sum(r["verified"] for r in records),
        "compilation_seconds": compilation_seconds,
        "decompilation_seconds": elapsed,
        "files": records,
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    else:
        print(text, end="")
    return 0 if all(r["verified"] for r in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
