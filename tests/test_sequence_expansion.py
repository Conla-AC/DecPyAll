"""List and tuple expansion preserve compiler folding and operand evaluation."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(xs):\n    return [1,*xs,2]\n"


class SequenceExpansionTests(unittest.TestCase):
    def check_expression(self, expression):
        original = compile(
            "def f(xs):\n    return " + expression + "\n",
            "fixture.py",
            "exec",
            dont_inherit=True,
        )
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_constant_lists(self):
        for expression in ["[1,2,3]", "[*(1,2)]", "[*(1,2,3)]", "[0,*(1,2,3)]"]:
            self.check_expression(expression)

    def test_dynamic_list_and_tuple(self):
        for expression in [
            "[first(),*values(),last()]",
            "(first(),*values(),last())",
            "(*xs,)",
        ]:
            self.check_expression(expression)

    def test_order_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("[1,*xs,2]", "[2,*xs,1]")))
