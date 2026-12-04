"""Alias erasure and handler-chain order require exact recompilation."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class ExceptionHandlerTests(unittest.TestCase):
    def check_roundtrips(self, samples):
        for source in samples:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_alias_assignment_and_returns(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    except ZeroDivisionError as error:\n        y = str(error)\n"
                    "    return y\n"
                ),
                (
                    "def f(x):\n    try:\n        return 1 / x\n"
                    "    except ZeroDivisionError as error:\n"
                    "        return str(error)\n"
                ),
                (
                    "def f(x):\n    try:\n        return 1 / x\n"
                    "    except ZeroDivisionError as error:\n        return error\n"
                ),
                (
                    "def f(x):\n    try:\n        return 1 / x\n"
                    "    except ZeroDivisionError as error:\n        y = error\n"
                    "    return y\n"
                ),
                (
                    "try:\n    y = 1 / x\nexcept ZeroDivisionError as error:\n"
                    "    y = str(error)\nz = y\n"
                ),
            ]
        )

    def test_multiple_typed_handlers_and_else(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    except ZeroDivisionError:\n        y = 0\n"
                    "    except TypeError:\n        y = 2\n"
                    "    else:\n        y += 1\n    return y\n"
                ),
                (
                    "def f(x):\n    try:\n        return 1 / x\n"
                    "    except ZeroDivisionError:\n        return 0\n"
                    "    except TypeError:\n        return 2\n"
                ),
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    except ZeroDivisionError as error:\n        y = str(error)\n"
                    "    except TypeError as error:\n        y = str(error)\n"
                    "    else:\n        y = 3\n    return y\n"
                ),
            ]
        )

    def test_bare_fallback_and_single_bare_handler(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    except ZeroDivisionError:\n        y = 0\n"
                    "    except:\n        y = 2\n    return y\n"
                ),
                (
                    "def f(x):\n    try:\n        return 1 / x\n"
                    "    except:\n        return 0\n"
                ),
            ]
        )

    def test_global_and_captured_alias_cells(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    global error\n    try:\n        return 1 / x\n"
                    "    except ZeroDivisionError as error:\n"
                    "        return str(error)\n"
                ),
                (
                    "def f(x):\n    try:\n        return 1 / x\n"
                    "    except ZeroDivisionError as error:\n"
                    "        def get():\n            return error\n        return get\n"
                ),
            ]
        )

    def test_alias_erasure_is_not_optional(self):
        source = (
            "def f(x):\n    try:\n        return 1 / x\n"
            "    except ZeroDivisionError as error:\n        return 0\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
        self.assertFalse(verify(original, source.replace(" as error", "")))
