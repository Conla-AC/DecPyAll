"""None guards short-circuit without evaluating the guarded call early."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    if x is None or predicate(x):\n        y = 1\n"
    "    else:\n        y = 2\n    return y\n"
)


class NoneGuardBooleanTests(unittest.TestCase):
    def test_none_and_not_none(self):
        for source in [SOURCE, SOURCE.replace("is None", "is not None")]:
            original = compile(source, "fixture.py", "exec", dont_inherit=True)
            recovered = translate(original)
            self.assertTrue(verify(original, recovered), recovered)
            self.assertEqual(recovered.count("predicate(x)"), 1)

    def test_guard_polarity_is_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("is None", "is not None")))
