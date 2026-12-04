"""Comparison middle operands must be evaluated once on every source path."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    if not 4 <= len(x) <= 7:\n        raise ValueError(x)\n"
    "    return x\n"
)


class ChainedComparisonTests(unittest.TestCase):
    def test_duplicated_failure(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("len(x)"), 1)

    def test_shared_failure(self):
        source = SOURCE.replace(
            "        raise", "        print(x)\n        print(x)\n        raise"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
