"""Returning handlers and continuing handlers share the original finalizer."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        y = 1 / x\n"
    "    except ZeroDivisionError as err:\n        return str(err)\n"
    "    except TypeError:\n        y = 2\n"
    "    finally:\n        print(x)\n    return y\n"
)


class MixedJoinTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_return_and_join(self):
        self.check_source(SOURCE)

    def test_constant_return_and_join(self):
        self.check_source(SOURCE.replace("return str(err)", "return None"))

    def test_return_with_normal_fallthrough(self):
        self.check_source(SOURCE.replace("    except TypeError:\n        y = 2\n", ""))

    def test_mutating_finalizer(self):
        self.check_source(SOURCE.replace("print(x)", "y = x + 1"))
