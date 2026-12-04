"""The second None operand may only be evaluated after the first test fails."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    if len(x)<7 or x[6] is None:\n        x = one(x)\n    return x\n"
)


class RightNoneConditionTests(unittest.TestCase):
    def test_polarities(self):
        for source in [SOURCE, SOURCE.replace("is None", "is not None")]:
            original = compile(source, "fixture.py", "exec", dont_inherit=True)
            self.assertTrue(verify(original, translate(original)))

    def test_guard_order_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(
            verify(
                original,
                SOURCE.replace("len(x)<7 or x[6] is None", "x[6] is None or len(x)<7"),
            )
        )
