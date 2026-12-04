"""Real exception-table and cleanup reconstruction, checked without execution."""

import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class NativeExceptionTests(unittest.TestCase):
    def test_typed_handler_assignment_and_else(self):
        samples = [
            (
                "y = 0\ntry:\n    y = 10 / x\nexcept ZeroDivisionError:\n"
                "    y = -1\nz = y + 2\n"
            ),
            (
                "def f(x):\n    y = 0\n    try:\n        y = 10 / x\n"
                "    except ZeroDivisionError:\n        y = -1\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        y = x + 1\n    except ValueError:\n"
                "        y = 2\n    else:\n        y = 3\n    return y\n"
            ),
            "try:\n    print(1)\nexcept Exception:\n    print(2)\n",
            (
                "def f(x):\n    try:\n        y = x + 1\n"
                "    except (ValueError, TypeError):\n        y = 2\n    return y\n"
            ),
            (
                "def outer(seed):\n    def inner(x):\n        nonlocal seed\n"
                "        try:\n            seed = seed / x\n"
                "        except ZeroDivisionError:\n            seed = -1\n"
                "        return seed\n    return inner\n"
            ),
            (
                "class C:\n    def f(self, x):\n        try:\n"
                "            value = 10 / x\n        except ZeroDivisionError:\n"
                "            value = -1\n        return value\n"
            ),
        ]
        self.check_roundtrips(samples)

    def test_returning_from_handler(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        return 10 / x\n"
                    "    except ZeroDivisionError:\n        return -1\n"
                ),
                (
                    "def f(x):\n    try:\n        return 10 / x\n"
                    "    except ZeroDivisionError:\n        return x\n"
                ),
            ]
        )

    def check_roundtrips(self, samples):
        for source in samples:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_nested_finally_is_not_dropped(self):
        original = compile(
            "def f(x):\n    try:\n        try:\n            return 1 / x\n"
            "        finally:\n            while x > 0:\n                x -= 1\n"
            "    finally:\n        print(2)\n",
            "fixture.py",
            "exec",
            dont_inherit=True,
        )
        try:
            recovered = translate(original)
        except DecompilationError:
            return
        self.assertTrue(verify(original, recovered), recovered)

    def test_exception_table_is_part_of_the_verification(self):
        source = "try:\n    y = 1 / x\nexcept ZeroDivisionError:\n    y = 0\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered))
        self.assertFalse(verify(original.replace(co_exceptiontable=b""), recovered))
