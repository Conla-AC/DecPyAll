"""Else exceptions belong to the outer finalizer, not the typed handler."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        y = 1 / x\n"
    "    except ZeroDivisionError:\n        y = 0\n"
    "    else:\n        y += 1\n"
    "    finally:\n        print(x)\n    return y\n"
)


class MixedElseTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertIn("else:", recovered)

    def test_else_boundary(self):
        self.check_source(SOURCE)

    def test_aliases_and_multiple_handlers(self):
        self.check_source(
            SOURCE.replace(
                "except ZeroDivisionError:", "except ZeroDivisionError as err:"
            )
            .replace("y = 0", "y = str(err)")
            .replace(
                "    else:\n",
                "    except TypeError as other:\n        y = str(other)\n    else:\n",
            )
        )

    def test_else_call(self):
        self.check_source(SOURCE.replace("y += 1", "y = str(y)"))

    def test_moving_else_into_try_fails_verification(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        wrong = SOURCE.replace(
            "        y = 1 / x\n", "        y = 1 / x\n        y += 1\n"
        )
        wrong = wrong.replace("    else:\n        y += 1\n", "")
        self.assertFalse(verify(original, wrong))
