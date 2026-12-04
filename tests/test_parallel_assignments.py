"""Parallel RHS evaluation must precede all bindings in original source order."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(x):\n    a,b = left(x),right(x)\n    return (a,b)\n"


class ParallelAssignmentTests(unittest.TestCase):
    def test_fused_unpack_at_branch_boundary(self):
        source = (
            "def f(x):\n    if x:\n        a,b=pair()\n"
            "    else:\n        a,b=other()\n    return (a,b)\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_fused_walrus_operand(self):
        source = "def f(x):\n    result = (t := produce(x)) + t\n    return result\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("produce(x)"), 1)

    def test_rhs_call_order(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("left(x)"), 1)
        self.assertEqual(recovered.count("right(x)"), 1)

    def test_old_values_visible_to_both_operands(self):
        source = "def f(a,b):\n    a,b = a+b,a-b\n    return (a,b)\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_sequential_rewrite_not_equivalent(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        wrong = SOURCE.replace(
            "a,b = left(x),right(x)", "b = right(x)\n    a = left(x)"
        )
        self.assertFalse(verify(original, wrong))
