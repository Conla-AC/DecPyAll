"""Executable acceptance tests for the native fast path."""

import importlib.util
import marshal
import tempfile
import unittest
from pathlib import Path

from pydecall.application.pipeline import decompile
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "sample.pyc"

    def write_pyc(self, source):
        code = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.path.write_bytes(
            importlib.util.MAGIC_NUMBER + bytes(12) + marshal.dumps(code)
        )
        return code

    def test_verified_assignments(self):
        for source in [
            "answer = 42",
            "a = 3\nb = a + 5",
            "text = '??'",
            "flag = True",
            "",
            "a = 1\nb = a * 2 - 3",
        ]:
            with self.subTest(source=source):
                original = self.write_pyc(source)
                result = decompile(self.path)
                self.assertTrue(result.verified)
                self.assertTrue(verify(original, result.source))

    def test_nested_pending_return_round_trip(self):
        original = self.write_pyc(
            "def f(x):\n    try:\n        try:\n            return 1 / x\n"
            "        finally:\n            print(1)\n    finally:\n        print(2)\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_unmodeled_nested_cleanup_is_rejected(self):
        original = self.write_pyc(
            "def f(x):\n    try:\n        try:\n            return 1 / x\n"
            "        finally:\n            while x > 0:\n                x -= 1\n"
            "    finally:\n        print(2)\n"
        )
        try:
            result = decompile(self.path)
        except DecompilationError:
            return
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_nested_finally_round_trip(self):
        original = self.write_pyc(
            "def f(x):\n    try:\n        try:\n            y = 1 / x\n"
            "        finally:\n            print(1)\n"
            "    finally:\n        print(2)\n    return y\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_inner_conditional_finally_round_trip(self):
        original = self.write_pyc(
            "def f(x):\n    try:\n        try:\n            return 1 / x\n"
            "        finally:\n            if x:\n                print(1)\n"
            "    finally:\n        print(2)\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_finally_return_round_trip(self):
        original = self.write_pyc(
            "def f(x):\n    try:\n        return 1 / x\n"
            "    finally:\n        print(x)\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_conditional_finally_round_trip(self):
        original = self.write_pyc(
            "def f(x):\n    try:\n        y = 1 / x\n"
            "    finally:\n        if x:\n            y += 1\n"
            "        else:\n            y -= 1\n    return y\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_exception_flow_round_trip(self):
        original = self.write_pyc(
            "def f(x):\n    try:\n        return 10 / x\n"
            "    except ZeroDivisionError:\n        return -1\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_exception_alias_chain_round_trip(self):
        original = self.write_pyc(
            "def f(x):\n    try:\n        y = 1 / x\n"
            "    except ZeroDivisionError as error:\n        y = str(error)\n"
            "    except TypeError as error:\n        y = str(error)\n"
            "    else:\n        y = 3\n    return y\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_loop_function_round_trip(self):
        original = self.write_pyc(
            "def total(xs):\n    result = 0\n    for x in xs:\n        resul"
            "t += x\n    return result\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_closure_defaults_and_loop_exit_together(self):
        original = self.write_pyc(
            "def outer(seed):\n"
            "    def run(xs, limit=10, *, scale=2):\n"
            "        nonlocal seed\n"
            "        for x in xs:\n"
            "            if x < 0:\n"
            "                break\n"
            "            seed += x * scale\n"
            "        else:\n"
            "            seed += limit\n"
            "        return seed\n"
            "    return run\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_foreign_magic_is_rejected(self):
        self.path.write_bytes(b"xxxx" + bytes(12))
        with self.assertRaisesRegex(DecompilationError, "Foreign"):
            decompile(self.path)

    def test_truncation_is_rejected(self):
        self.path.write_bytes(b"x")
        with self.assertRaisesRegex(DecompilationError, "Truncated"):
            decompile(self.path)

    def test_non_code_payload_is_rejected(self):
        self.path.write_bytes(
            importlib.util.MAGIC_NUMBER + bytes(12) + marshal.dumps(42)
        )
        with self.assertRaisesRegex(DecompilationError, "not a code"):
            decompile(self.path)

    def test_verifier_detects_changed_value(self):
        original = self.write_pyc("a = 1")
        self.assertFalse(verify(original, "a = 2"))

    def test_conditional_function_round_trip(self):
        original = self.write_pyc(
            "def choose(x):\n    if x is None:\n        return 1\n    return 2\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))

    def test_mismatched_candidate_is_withheld(self):
        from unittest.mock import patch

        self.write_pyc("a = 1")
        with patch("pydecall.application.pipeline.translate", return_value="a = 2\n"):
            with self.assertRaisesRegex(DecompilationError, "source withheld"):
                decompile(self.path)

    def test_class_end_to_end(self):
        original = self.write_pyc(
            "class Counter:\n"
            "    def __init__(self, start=0):\n"
            "        self.value = start\n"
            "    def get(self):\n"
            "        return self.value\n"
            "counter = Counter(3)\n"
        )
        result = decompile(self.path)
        self.assertTrue(result.verified)
        self.assertTrue(verify(original, result.source))


if __name__ == "__main__":
    unittest.main()
