"""Single-file and streaming directory decompilation with explicit failures."""

import argparse
import json
import os
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from pydecall import __version__
from pydecall.application.pipeline import decompile_many
from pydecall.core.errors import DecompilationError
from pydecall.frontend.headers import compatibility, inspect_pyc


def _atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="pydecall")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("input", type=Path, nargs="*")
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument(
        "--inspect", action="store_true", help="Identify PYC headers as JSON"
    )
    parser.add_argument(
        "--versions", action="store_true", help="Show version routes and gaps as JSON"
    )
    parser.add_argument(
        "--report", type=Path, help="Write per-file verification results as JSON"
    )
    parser.add_argument(
        "--python",
        type=Path,
        help="Use this trusted interpreter, including its exact patch release",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="Compile and verify the bounded built-in smoke corpus",
    )
    args = parser.parse_args()
    if args.validate and args.versions:
        parser.error("--validate cannot be combined with --versions")
    if args.versions:
        print(json.dumps(compatibility(), indent=2))
        return 0
    if not args.input and not args.validate:
        parser.error("provide a PYC file or directory")
    try:
        if args.validate:
            if args.input or args.output or args.inspect:
                parser.error(
                    "--validate accepts --python and --report without PYC inputs"
                )
            from pydecall.validation.corpus import validate_corpus

            compiler = args.python or Path(sys.executable)
            if args.report and args.report.resolve() == compiler.resolve():
                raise DecompilationError("Report path collides with the compiler")
            report = validate_corpus(compiler)
            text = json.dumps(report, indent=2) + "\n"
            if args.report:
                _atomic_write(args.report, text)
            else:
                sys.stdout.write(text)
            return 1 if report["failed"] else 0
        selected_interpreter = None
        if args.python:
            from pydecall.validation.interpreters import probe_interpreter

            identity = probe_interpreter(args.python)
            selected_interpreter = identity.executable
        paths = []
        seen = set()
        destinations = {}
        output_paths = set()
        batch = len(args.input) > 1 or any(path.is_dir() for path in args.input)
        if batch and not args.output and not args.inspect:
            parser.error("directory/multiple inputs require an output directory")
        for entry in args.input:
            candidates = sorted(entry.rglob("*.pyc")) if entry.is_dir() else [entry]
            for path in candidates:
                if path.resolve() in seen:
                    continue
                seen.add(path.resolve())
                relative = (
                    path.relative_to(entry) if entry.is_dir() else Path(path.name)
                )
                if args.output:
                    destination = (
                        args.output / relative.with_suffix(".py")
                        if batch
                        else args.output
                    )
                    if destination.resolve() in output_paths:
                        raise DecompilationError(
                            "Multiple inputs map to the same output file"
                        )
                    destinations[path] = destination.resolve()
                    output_paths.add(destination.resolve())
                paths.append(path)
        protected = {path.resolve() for path in paths}
        if not paths:
            raise DecompilationError("No PYC files found")
        if protected.intersection(destinations.values()):
            raise DecompilationError("Refusing to overwrite an input PYC")
        if args.report and (
            args.report.resolve() in protected
            or args.report.resolve() in destinations.values()
        ):
            raise DecompilationError("Report path collides with an input or output")
        if args.inspect:
            print(
                json.dumps(
                    [
                        {"path": str(path), **inspect_pyc(path).as_dict()}
                        for path in paths
                    ],
                    indent=2,
                )
            )
            return 0
        report = []
        failed = 0
        for item in decompile_many(paths, interpreter=selected_interpreter):
            record = {"path": str(item.path), "verified": item.result is not None}
            if item.result is None:
                failed += 1
                record["error"] = item.error
                print(f"pydecall: {item.path}: {item.error}", file=sys.stderr)
            else:
                result = item.result
                record.update(
                    {k: v for k, v in asdict(result).items() if k != "source"}
                )
                if args.output:
                    _atomic_write(destinations[item.path], result.source)
                    record["output"] = str(destinations[item.path])
                else:
                    sys.stdout.write(result.source)
            report.append(record)
        if args.report:
            _atomic_write(
                args.report,
                json.dumps(
                    {
                        "version": __version__,
                        "files": report,
                        "verified": len(paths) - failed,
                        "failed": failed,
                    },
                    indent=2,
                )
                + "\n",
            )
        if batch:
            print(
                f"pydecall: {len(paths) - failed} verified, {failed} rejected",
                file=sys.stderr,
            )
        return 1 if failed else 0
    except (OSError, DecompilationError) as exc:
        print(f"pydecall: {exc}", file=sys.stderr)
        return 2
