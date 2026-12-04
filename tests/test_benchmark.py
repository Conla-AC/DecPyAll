"""Benchmark failures must remain visible rather than bias the successful set."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools import benchmark


class BenchmarkTests(unittest.TestCase):
    def test_negative_warmups_rejected(self):
        with (
            patch("sys.argv", ["benchmark", "--warmups", "-1"]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as raised,
        ):
            benchmark.main()
        self.assertEqual(raised.exception.code, 2)

    def test_independent_directory_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ["a.py", "b.py"]:
                (root / name).write_text("answer = 1\n", encoding="utf-8")
            output = root / "report.json"
            with (
                patch(
                    "sys.argv",
                    [
                        "benchmark",
                        "--source-dir",
                        str(root),
                        "--max-files",
                        "1",
                        "--iterations",
                        "1",
                        "--warmups",
                        "0",
                        "--output",
                        str(output),
                    ],
                ),
                patch.object(
                    benchmark,
                    "decompile",
                    return_value=SimpleNamespace(verified=True, backend="test-only"),
                ) as decompile_mock,
                patch.object(
                    benchmark.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 0, "[3,12,10]", ""),
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                benchmark.main()
                self.assertEqual(decompile_mock.call_count, 1)
            report = json.loads(output.read_text())
        self.assertEqual(report["corpus_files"], 1)
        self.assertEqual(report["warmups_per_file"], 0)
        self.assertEqual(len(report["results"]), 1)
        self.assertEqual(report["results"][0]["fixture"], "0000_a")
        self.assertEqual(report["failures"], [])

    def test_failure_is_reported_and_nonzero(self):
        def decompile(path):
            if path.stem == "assignment":
                raise RuntimeError("fixture rejection")
            return SimpleNamespace(verified=True, backend="test-only")

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            with (
                patch(
                    "sys.argv",
                    ["benchmark", "--iterations", "1", "--output", str(output)],
                ),
                patch.object(benchmark, "decompile", side_effect=decompile),
                patch.object(
                    benchmark.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 0, "[3,12,10]", ""),
                ),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as raised,
            ):
                benchmark.main()
            self.assertEqual(raised.exception.code, 1)
            report = json.loads(output.read_text())
        self.assertEqual(len(report["results"]), len(benchmark.CORPUS) - 1)
        self.assertEqual(report["failures"][0]["fixture"], "assignment")
        self.assertEqual(report["failures"][0]["error"], "fixture rejection")
        self.assertEqual(len(report["compiler_sha256"]), 64)
