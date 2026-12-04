"""Iterator-protected exception regions retain stack depth and loop edges."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(xs):\n    for x in xs:\n        try:\n            print(x)\n"
    "        except ValueError:\n            print(0)\n    return 1\n"
)


class LoopExceptionTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_iterator_is_preserved(self):
        self.check_source(SOURCE)

    def test_alias(self):
        self.check_source(
            SOURCE.replace("except ValueError:", "except ValueError as err:").replace(
                "print(0)", "print(err)"
            )
        )

    def test_multiple_handlers(self):
        self.check_source(
            SOURCE.replace(
                "    return 1\n",
                "        except TypeError:\n            print(2)\n    return 1\n",
            )
        )
