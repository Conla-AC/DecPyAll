"""Negative worker contracts: never publish a mismatched candidate."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydecall.backends.modern import decompile_with_worker
from pydecall.core.errors import DecompilationError
from pydecall.validation.interpreters import InterpreterIdentity
from pydecall.validation.worker_protocol import (
    checked_response,
    request_schema_is_valid,
)


class WorkerRejectionTests(unittest.TestCase):
    def test_host_fails_closed_on_timeout_worker_error_and_bad_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.pyc"
            path.write_bytes(bytes.fromhex("f30d0d0a") + bytes(12))
            identity = InterpreterIdentity(
                (3, 13, 2), "test", "f30d0d0a", sys.executable, "hash"
            )
            failures = [
                subprocess.TimeoutExpired("worker", 30),
                subprocess.CompletedProcess([], 2, b"", b"failure"),
                subprocess.CompletedProcess([], 0, b"not json", b""),
            ]
            for failure in failures:
                with self.subTest(failure=str(failure)):
                    with patch.dict(
                        os.environ, {"PYDECALL_PYTHON_3_13": sys.executable}, clear=True
                    ):
                        with patch(
                            "pydecall.backends.modern._identity", return_value=identity
                        ):
                            with patch(
                                "pydecall.backends.modern.subprocess.run"
                            ) as run:
                                if isinstance(failure, Exception):
                                    run.side_effect = failure
                                else:
                                    run.return_value = failure
                                with self.assertRaises(DecompilationError):
                                    decompile_with_worker(path)

    def test_boolean_is_not_a_schema_version(self):
        self.assertFalse(request_schema_is_valid({"schema": True}))
        self.assertTrue(request_schema_is_valid({"schema": 1}))

    def test_response_rejections(self):
        valid = {
            "schema": 1,
            "verified": True,
            "source": "a = 1\n",
            "input_sha256": "a" * 64,
            "magic_hex": "f30d0d0a",
            "verification_interpreter": [3, 13, 2],
        }
        arguments = dict(digest="a" * 64, magic="f30d0d0a", release=(3, 13, 2))
        self.assertEqual(checked_response(valid, **arguments), "a = 1\n")
        for field, value in [
            ("schema", True),
            ("schema", 2),
            ("verified", 1),
            ("verified", False),
            ("input_sha256", "b" * 64),
            ("magic_hex", "cb0d0d0a"),
            ("verification_interpreter", [3, 13, 99]),
            ("verification_interpreter", [3.0, 13, 2]),
            ("source", None),
        ]:
            with self.subTest(field=field, value=value):
                with self.assertRaises(DecompilationError):
                    checked_response(valid | {field: value}, **arguments)
        with self.assertRaises(DecompilationError):
            checked_response([], **arguments)
