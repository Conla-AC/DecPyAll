"""Else return expressions keep their own outer-finalizer protection."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        y = 1 / x\n"
    "    except ZeroDivisionError as err:\n        return str(err)\n"
    "    else:\n        return y + 1\n"
    "    finally:\n        print(x)\n"
)


class MixedElseReturnTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertIn("else:", recovered)

    def test_else_return(self):
        self.check_source(SOURCE)

    def test_multiple_alias_handlers(self):
        self.check_source(
            SOURCE.replace(
                "    else:\n",
                "    except TypeError as other:\n        return str(other)\n"
                "    else:\n",
            )
        )

    def test_mutation_and_constant_return(self):
        self.check_source(SOURCE.replace("print(x)", "y = x + 1"))
        self.check_source(SOURCE.replace("return y + 1", "y += 1\n        return 7"))

    def test_return_moved_into_try_is_rejected(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        wrong = SOURCE.replace(
            "        y = 1 / x\n", "        y = 1 / x\n        return y + 1\n"
        )
        wrong = wrong.replace("    else:\n        return y + 1\n", "")
        self.assertFalse(verify(original, wrong))
