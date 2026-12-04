"""Real process reuse and continued processing after rejected files."""

import base64
import hashlib
import importlib.util
import json
import marshal
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pydecall.application.pipeline import decompile_many
from pydecall.backends.worker_pool import WorkerPool
from pydecall.core.errors import DecompilationError
from pydecall.frontend.headers import compatibility, inspect_header
from pydecall.frontend.pyc import load_pyc_bytes


def pyc(source):
    return (
        importlib.util.MAGIC_NUMBER
        + bytes(12)
        + marshal.dumps(compile(source, "fixture.py", "exec"))
    )


class BatchTests(unittest.TestCase):
    def test_worker_process_reused_and_recovers_from_a_rejected_input(self):
        data = pyc("answer=42\n")
        request = {
            "schema": 1,
            "pyc_base64": base64.b64encode(data).decode(),
            "input_sha256": hashlib.sha256(data).hexdigest(),
        }
        with WorkerPool() as pool:
            self.assertTrue(pool.call(Path(sys.executable), request)["verified"])
            process = next(iter(pool._workers.values())).process
            failure = pool.call(
                Path(sys.executable), request | {"input_sha256": "0" * 64}
            )
            self.assertFalse(failure["verified"])
            self.assertNotIn("source", failure)
            self.assertTrue(pool.call(Path(sys.executable), request)["verified"])
            self.assertIs(next(iter(pool._workers.values())).process, process)
        self.assertIsNotNone(process.poll())
        with self.assertRaises(DecompilationError):
            pool.call(Path(sys.executable), request)

    def test_batch_continues_after_invalid_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [root / name for name in ("good.pyc", "bad.pyc", "last.pyc")]
            for path, data in zip(
                paths, (pyc("a=1"), b"invalid", pyc("b=2")), strict=True
            ):
                path.write_bytes(data)
            results = list(decompile_many(paths))
            self.assertEqual(
                [r.result is not None for r in results], [True, False, True]
            )
            self.assertIsNotNone(results[1].error)

    def test_cli_directory_keeps_layout_and_reports_rejections(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input" / "pkg"
            source.mkdir(parents=True)
            (source / "good.pyc").write_bytes(pyc("a=1"))
            (source / "bad.pyc").write_bytes(b"invalid")
            output = root / "output"
            report = root / "results.json"
            run = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pydecall",
                    str(root / "input"),
                    "-o",
                    str(output),
                    "--report",
                    str(report),
                ],
                capture_output=True,
                env=os.environ,
                timeout=30,
            )
            self.assertEqual(run.returncode, 1, run.stderr)
            self.assertTrue((output / "pkg/good.py").exists())
            self.assertFalse((output / "pkg/bad.py").exists())
            result = json.loads(report.read_text())
            self.assertEqual((result["verified"], result["failed"]), (1, 1))

    def test_native_loader_rejects_trailing_marshal_bytes(self):
        with self.assertRaisesRegex(DecompilationError, "Trailing"):
            load_pyc_bytes(pyc("a=1") + b"trailing")

    def test_header_identification_does_not_guess_patch_versions(self):
        header = inspect_header(pyc("a=1"))
        self.assertIn(sys.version_info[:2], header.versions)
        self.assertEqual(header.header_size, 16)
        self.assertEqual(len(compatibility()), 31)
        self.assertTrue(
            all(not item["full_language_verified"] for item in compatibility())
        )
