"""Small reproducible compile-only corpus benchmark, not a broad speed claim."""

import argparse
import hashlib
import importlib.util
import json
import marshal
import platform
import statistics
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from pydecall import __version__
from pydecall.application.pipeline import decompile

CORPUS = {
    "assignment": "a = 1\nb = a + 2\n",
    "function": "def add(a, b):\n    return a + b\n",
    "conditional": (
        "def choose(x):\n    if x is None:\n        return 1\n    return 2\n"
    ),
    "nested": (
        "def choose(x, y):\n    if x:\n        if y:\n            return 1\n"
        "        else:\n            return 2\n    else:\n        return 3\n"
    ),
    "call": "def add(a, b):\n    return a + b\nanswer = add(1, 2)\n",
    "while": "def f(n):\n    while n > 0:\n        n -= 1\n    return n\n",
    "for": "def f(xs):\n    y = 0\n    for x in xs:\n        y += x\n    return y\n",
    "closure": "def f(x):\n    def g(y):\n        return x + y\n    return g\n",
    "typed_except": (
        "def f(x):\n    try:\n        return 1 / x\n"
        "    except ZeroDivisionError:\n        return -1\n"
    ),
    "finally": "def f(x):\n    try:\n        return 1 / x\n"
    "    finally:\n        print(x)\n",
    "mixed": "def f(x):\n    try:\n        y = 1 / x\n"
    "    except ZeroDivisionError:\n        y = 0\n"
    "    finally:\n        print(x)\n    return y\n",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--warmups", type=int, default=5)
    parser.add_argument(
        "--compiler", type=Path, help="Explicit trusted fixture compiler"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--source-dir", type=Path, help="Compile-only independent corpus"
    )
    parser.add_argument("--max-files", type=int, default=20)
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("iterations must be positive")
    if args.warmups < 0:
        parser.error("warmups must be nonnegative")
    if args.max_files < 1:
        parser.error("max-files must be positive")
    corpus = dict(CORPUS)
    provenance = "self-authored"
    if args.source_dir:
        import tokenize

        source_root = args.source_dir.resolve(strict=True)
        paths = sorted(source_root.rglob("*.py"))[: args.max_files]
        if not paths:
            parser.error("source-dir has no Python source files")
        corpus = {}
        for number, path in enumerate(paths):
            if path.stat().st_size > 1024 * 1024:
                parser.error("corpus source exceeds 1 MiB limit")
            with tokenize.open(path) as stream:
                corpus[f"{number:04d}_{path.stem}"] = stream.read()
        provenance = str(source_root)
    root = Path(__file__).resolve().parent.parent
    directory = root / ".state/benchmark"
    directory.mkdir(exist_ok=True)
    results = []
    failures = []
    compiler = args.compiler.resolve() if args.compiler else Path(sys.executable)
    metadata = subprocess.run(
        [
            str(compiler),
            "-E",
            "-S",
            "-c",
            "import sys,json; print(json.dumps(list(sys.version_info[:3])))",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    target = json.loads(metadata.stdout)
    for name, source in corpus.items():
        try:
            fixture = directory / (name + ".pyc")
            if args.compiler:
                source_path = directory / (name + ".py")
                source_path.write_text(source, encoding="utf-8")
                subprocess.run(
                    [
                        str(compiler),
                        "-E",
                        "-S",
                        "-c",
                        "import sys,py_compile; py_compile.compile(sys.argv[1], "
                        "cfile=sys.argv[2], doraise=True)",
                        str(source_path),
                        str(fixture),
                    ],
                    capture_output=True,
                    timeout=30,
                    check=True,
                )
            else:
                code = compile(source, name + ".py", "exec", dont_inherit=True)
                fixture.write_bytes(
                    importlib.util.MAGIC_NUMBER + bytes(12) + marshal.dumps(code)
                )
            for _ in range(args.warmups):
                if not decompile(fixture).verified:
                    raise RuntimeError("Unverified warmup result")
            times = []
            for _ in range(args.iterations):
                start = perf_counter()
                result = decompile(fixture)
                times.append(perf_counter() - start)
                if not result.verified:
                    raise RuntimeError("Unverified result in benchmark")
            ordered = sorted(times)
            results.append(
                {
                    "fixture": name,
                    "iterations": args.iterations,
                    "p50_ms": statistics.median(times) * 1000,
                    "p95_ms": ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)]
                    * 1000,
                    "verified_results": len(times),
                    "input_bytes": fixture.stat().st_size,
                    "input_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
                    "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
                    "backend": result.backend,
                    "files_per_second": len(times) / sum(times),
                }
            )
        except Exception as exc:
            failures.append(
                {
                    "fixture": name,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
                }
            )

    report = {
        "project_version": __version__,
        "python": sys.version,
        "compiler": str(compiler),
        "compiler_version": target,
        "corpus_origin": provenance,
        "corpus_files": len(corpus),
        "warmups_per_file": args.warmups,
        "compiler_sha256": hashlib.sha256(compiler.read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "mode": (
            "serial, file-read+translate+compile-verify; warmups recorded explicitly"
        ),
        "limitations": (
            "Bounded corpus, not universal syntax or real-package coverage;"
            " includes per-request worker startup when used;"
            " fixture compilation excluded; no peak-memory measurement."
        ),
        "results": results,
        "failures": failures,
    }
    destination = args.output or directory / "results.json"
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(destination)
    print(json.dumps(results))
    if failures:
        print(json.dumps(failures), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
