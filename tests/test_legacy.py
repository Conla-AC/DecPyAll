"""Real legacy integration tests; opt in with a matching interpreter."""

import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from pydecall.application.pipeline import decompile
from pydecall.core.errors import DecompilationError
from pydecall.frontend.instructions import decode_pyc


@unittest.skipUnless(
    os.environ.get("PYDECALL_PYTHON_2_7") and importlib.util.find_spec("uncompyle6"),
    "Requires legacy extra and explicit Python 2.7 interpreter",
)
class LegacyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "fixture.py"

    def compile_fixture(self, source):
        self.path.write_text(source, encoding="ascii")
        result = subprocess.run(
            [
                os.environ["PYDECALL_PYTHON_2_7"],
                "-E",
                "-S",
                "-m",
                "py_compile",
                str(self.path),
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.path.with_suffix(".pyc")

    def test_real_python27_assignment(self):
        result = decompile(self.compile_fixture("answer = 42\n"))
        self.assertTrue(result.verified)
        self.assertEqual(result.backend, "uncompyle6")
        self.assertIn("answer = 42", result.source)

    def test_python27_none_branch_without_else(self):
        path = self.compile_fixture(
            "def choose(x):\n    if x is None:\n        return 1\n    return 2\n"
        )
        result = decompile(path)
        self.assertTrue(result.verified)
        self.assertNotIn("else:", result.source)

    def test_python27_explicit_else_is_preserved(self):
        path = self.compile_fixture(
            "def choose(x):\n    if x is None:\n        return 1\n"
            "    else:\n        return 2\n"
        )
        result = decompile(path)
        self.assertTrue(result.verified)
        self.assertIn("else:", result.source)

    def test_real_python27_function_and_branch(self):
        path = self.compile_fixture(
            "def choose(x):\n    if x:\n        return 7\n    return 9\n"
        )
        result = decompile(path)
        self.assertTrue(result.verified)
        self.assertIn("def choose", result.source)

    def test_real_python27_unicode_and_long(self):
        result = decompile(self.compile_fixture("text = u'abc'\nnumber = 42L\n"))
        self.assertTrue(result.verified)

    def test_python27_decoding_matches_its_own_opcode_definitions(self):
        path = self.compile_fixture("a = 1\nb = a + 2\n")
        normalized = decode_pyc(path)
        # Independent oracle: the actual target interpreter's dis/opcode module.
        command = (
            "import dis,json,marshal,sys; "
            "f=open(sys.argv[1],'rb'); f.read(8); c=marshal.load(f); "
            "i=0; result=[]\n"
            "while i<len(c.co_code):\n"
            " op=ord(c.co_code[i]); size=3 if op>=dis.HAVE_ARGUMENT else 1\n"
            " arg=ord(c.co_code[i+1])+256*ord(c.co_code[i+2]) if size==3 else None\n"
            " result.append([i,dis.opname[op],arg,size]); i+=size\n"
            "print(json.dumps(result))"
        )
        run = subprocess.run(
            [os.environ["PYDECALL_PYTHON_2_7"], "-E", "-S", "-c", command, str(path)],
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        expected = json.loads(run.stdout)
        actual = [[i.offset, i.opname, i.arg, i.size] for i in normalized.instructions]
        self.assertEqual(actual, expected)

    def test_missing_interpreter_fails_closed(self):
        path = self.compile_fixture("answer = 42\n")
        from unittest.mock import patch

        with patch.dict(os.environ):
            del os.environ["PYDECALL_PYTHON_2_7"]
            with self.assertRaisesRegex(DecompilationError, "Set PYDECALL"):
                decompile(path)
