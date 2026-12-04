"""Target-generated PYC files, verified by their actual target interpreters."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pydecall.application.pipeline import decompile_many

SAMPLES = [
    "answer = 42\n",
    "def f(x, y=1):\n    return x+y\n",
    "f = lambda x=1: x+1\n",
    "def f(x):\n    if x is None:\n        return 1\n    return 2\n",
    "def f(n):\n    while n > 0:\n        n -= 1\n    return n\n",
    "def f(xs):\n    total=0\n    for x in xs:\n        total+=x\n    return total\n",
    "def f(k, v):\n    return {k:v, 42:...}\n",
    "def f(x):\n    return {1, *x, 3}\n",
    "class C(B):\n    def f(self):\n        return super().f()\n",
    "def f(x: annotation() = default()) -> result_type():\n    return x\n",
    "from __future__ import annotations\ndef f(x: list[str])->int:\n    return x\n",
]


def target_test(minor):
    executable = os.environ.get(f"PYDECALL_PYTHON_3_{minor}")

    @unittest.skipUnless(
        executable and sys.version_info[:2] >= (3, 12),
        f"Requires configured Python 3.{minor} and 3.12+ host",
    )
    def run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = []
            for number, source in enumerate(SAMPLES):
                path = root / f"fixture{number}.pyc"
                run = subprocess.run(
                    [
                        executable,
                        "-I",
                        "-S",
                        "-c",
                        "import importlib.util,marshal,sys; "
                        "code=compile(sys.stdin.read(),'fixture.py','exec',"
                        "dont_inherit=True); "
                        "open(sys.argv[1],'wb').write(importlib.util.MAGIC_NUMBER"
                        "+bytes(12)+marshal.dumps(code))",
                        str(path),
                    ],
                    input=source.encode(),
                    capture_output=True,
                    timeout=30,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                paths.append(path)
            results = list(decompile_many(paths))
            for item in results:
                self.assertIsNotNone(item.result, item.error)
                self.assertTrue(item.result.verified)
                self.assertEqual(item.result.verification_interpreter[:2], (3, minor))

    return run


class CrossVersionTests(unittest.TestCase):
    for minor in range(9, 16):
        locals()[f"test_python_3_{minor}"] = target_test(minor)
