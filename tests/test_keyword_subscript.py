"""Preserve keyword order, operand order and target subscript encoding."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class KeywordSubscriptTests(unittest.TestCase):
    def test_store_operand_evaluation_order(self):
        source = "def f():\n    container()[key()] = value()\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("value()"), 1)

    def test_keyword_order_and_nested_calls(self):
        for expression in [
            "sink(x, key=2)",
            "sink(z=left(), a=right())",
            "sink(key=other(x, flag=True))",
        ]:
            with self.subTest(expression=expression):
                original = compile(
                    "def f(x):\n    return " + expression + "\n",
                    "fixture.py",
                    "exec",
                    dont_inherit=True,
                )
                self.assertTrue(verify(original, translate(original)))

    def test_subscript_operands(self):
        for expression in ["x[1]", "x[left()]", "sink(x[key()], flag=True)"]:
            with self.subTest(expression=expression):
                original = compile(
                    "def f(x):\n    return " + expression + "\n",
                    "fixture.py",
                    "exec",
                    dont_inherit=True,
                )
                self.assertTrue(verify(original, translate(original)))

    def test_keyword_order_is_not_normalized(self):
        source = "def f():\n    return sink(z=left(), a=right())\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(
            verify(
                original, source.replace("z=left(), a=right()", "a=right(), z=left()")
            )
        )
