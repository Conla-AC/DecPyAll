"""Sequential handler regions must not become nested finalizers."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        y = one(x)\n"
    "    except ValueError:\n        y = 1\n"
    "    try:\n        y = two(y)\n    except TypeError:\n        y = 2\n"
    "    return y\n"
)


class AdjacentExceptionTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_two_regions(self):
        self.check_source(SOURCE)

    def test_alias_cleanup(self):
        self.check_source(
            SOURCE.replace("except ValueError:", "except ValueError as err:").replace(
                "y = 1", "y = str(err)"
            )
        )

    def test_three_regions(self):
        self.check_source(
            SOURCE.replace(
                "    return y\n",
                "    try:\n        y = three(y)\n    except OSError:\n        y = 3\n"
                "    return y\n",
            )
        )
