"""Negated disjunctions share a continue entry without duplicating operands."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(xs):\n    for x in xs:\n        if not x or '.' in x:\n"
    "            continue\n        print(x)\n"
)


class NegatedOrContinueTests(unittest.TestCase):
    def test_negated_disjunction(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_call_operand_order(self):
        source = SOURCE.replace("not x or '.' in x", "not left(x) or right(x)")
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("left(x)"), 1)
        self.assertEqual(recovered.count("right(x)"), 1)
