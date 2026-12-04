"""Statement tests must preserve short-circuit edge destinations."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(a,b):\n    if a or b:\n        x = 1\n"
    "    else:\n        x = 2\n    return x\n"
)


class BooleanStatementTests(unittest.TestCase):
    def test_four_operand_chains(self):
        for condition in [
            "a and b and c and d",
            "a or b or c or d",
            "(a or b) and (c or d)",
        ]:
            source = SOURCE.replace("f(a,b)", "f(a,b,c,d)").replace("a or b", condition)
            with self.subTest(condition=condition):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertTrue(verify(original, translate(original)))

    def test_grouped_calls_and_wrong_grouping(self):
        source = SOURCE.replace("f(a,b)", "f(a,b,c)").replace(
            "a or b", "left(a) and (middle(b) or right(c))"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        for call in ["left(a)", "middle(b)", "right(c)"]:
            self.assertEqual(recovered.count(call), 1)
        wrong = source.replace(
            "left(a) and (middle(b) or right(c))", "(left(a) and middle(b)) or right(c)"
        )
        self.assertFalse(verify(original, wrong))

    def test_three_operand_chains(self):
        for condition in [
            "a and b and c",
            "a or b or c",
            "(a or b) and c",
            "a and (b or c)",
        ]:
            source = SOURCE.replace("f(a,b)", "f(a,b,c)").replace("a or b", condition)
            with self.subTest(condition=condition):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertTrue(verify(original, translate(original)))

    def test_chain_wrong_grouping_is_not_equivalent(self):
        source = SOURCE.replace("f(a,b)", "f(a,b,c)")
        source = source.replace("a or b", "(a or b) and c")
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(
            verify(original, source.replace("(a or b) and c", "a or (b and c)"))
        )

    def test_and_or_statement_edges(self):
        for operator in ["and", "or"]:
            source = SOURCE.replace("a or b", "a " + operator + " b")
            original = compile(source, "fixture.py", "exec", dont_inherit=True)
            recovered = translate(original)
            self.assertTrue(verify(original, recovered), recovered)

    def test_call_operand_evaluated_once(self):
        source = SOURCE.replace("a or b", "left(a) or right(b)")
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("left(a)"), 1)
        self.assertEqual(recovered.count("right(b)"), 1)

    def test_wrong_operator_fails_verification(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("a or b", "a and b")))
