"""Finalizers must survive normal, returning and exceptional exits unchanged."""

import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class NativeFinallyTests(unittest.TestCase):
    def check_roundtrips(self, sources):
        for source in sources:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_plain_finally_statements(self):
        self.check_roundtrips(
            [
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    finally:\n        print(x)\n    return y\n",
                "def f(x):\n    try:\n        y = x + 1\n"
                "    finally:\n        y += 1\n    return y\n",
                "y = 0\ntry:\n    y = 1 / x\nfinally:\n    print(y)\nz = y + 1\n",
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    finally:\n        pass\n    return y\n",
                (
                    "def outer(seed):\n    def f(x):\n        nonlocal seed\n"
                    "        try:\n            seed = seed / x\n"
                    "        finally:\n            seed += 1\n        return seed\n"
                    "    return f\n"
                ),
                (
                    "class C:\n    def f(self, x):\n        try:\n"
                    "            y = 1 / x\n"
                    "        finally:\n            self.value = x\n        return y\n"
                ),
            ]
        )

    def test_held_return_value(self):
        self.check_roundtrips(
            [
                "def f(x):\n    try:\n        return 1 / x\n"
                "    finally:\n        print(x)\n",
                "def f(x):\n    try:\n        y = x + 1\n        return y\n"
                "    finally:\n        print(x)\n",
                "def f(x):\n    try:\n        return x\n    finally:\n        x += 1\n",
            ]
        )

    def test_raising_body_and_raise_syntax(self):
        self.check_roundtrips(
            [
                "def f(x):\n    try:\n        raise ValueError(x)\n"
                "    finally:\n        print(x)\n",
                "def f(x):\n    raise ValueError(x) from None\n",
            ]
        )

    def test_finally_table_not_ignored(self):
        source = "try:\n    x = 1 / y\nfinally:\n    print(x)\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered))
        self.assertFalse(verify(original.replace(co_exceptiontable=b""), recovered))

    def test_complex_nested_cleanup_is_not_silently_erased(self):
        source = (
            "def f(x):\n    try:\n        try:\n            return 1 / x\n"
            "        finally:\n            while x > 0:\n                x -= 1\n"
            "    finally:\n        print(2)\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        try:
            recovered = translate(original)
        except DecompilationError:
            return
        self.assertTrue(verify(original, recovered), recovered)
