"""Loop-tail true bodies preserve membership opcode and branch polarity."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(xs, mapping):\n    for x in xs:\n        if x not in mapping:\n"
    "            mapping[x] = 1\n    return mapping\n"
)


class LoopConditionPolarityTests(unittest.TestCase):
    def test_membership_polarity(self):
        for source in [SOURCE, SOURCE.replace("not in", "in")]:
            original = compile(source, "fixture.py", "exec", dont_inherit=True)
            self.assertTrue(verify(original, translate(original)))

    def test_call_condition_once(self):
        source = SOURCE.replace("x not in mapping", "predicate(x)")
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("predicate(x)"), 1)
