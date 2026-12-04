"""Successful try break and handled continue must share the correct iterator."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(xs):\n    for x in xs:\n        try:\n            y = one(x)\n"
    "        except ValueError:\n            pass\n        else:\n            break\n"
    "    else:\n        y = 0\n    return y\n"
)


class LoopExceptionBreakTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_success_break_and_loop_else(self):
        self.check_source(SOURCE)

    def test_alias_handler(self):
        self.check_source(
            SOURCE.replace("except ValueError:", "except ValueError as err:").replace(
                "            pass", "            print(err)"
            )
        )
