"""A proven loop handler composes with following empty-stack handlers."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(xs):\n    for x in xs:\n        try:\n            print(x)\n"
    "        except ValueError:\n            print(0)\n"
    "    try:\n        y = one()\n    except TypeError:\n        y = 2\n"
    "    return y\n"
)


class ComposedLoopExceptionTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_loop_then_empty_stack(self):
        self.check_source(SOURCE)

    def test_loop_alias(self):
        self.check_source(
            SOURCE.replace("except ValueError:", "except ValueError as err:").replace(
                "print(0)", "print(err)"
            )
        )

    def test_two_following_handlers(self):
        self.check_source(
            SOURCE.replace(
                "    return y\n",
                "    try:\n        y = two(y)\n    except OSError:\n        y = 3\n"
                "    return y\n",
            )
        )
