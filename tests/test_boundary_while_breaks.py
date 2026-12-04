"""A loop break may share a return tail just beyond its parent render slice."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(node,limit,flag):\n    result = []\n    if flag:\n        print(flag)\n"
    "    elif node is not None:\n        while node is not None:\n"
    "            if limit is not None:\n                if limit <= 0:\n"
    "                    break\n                limit -= 1\n"
    "            result.append(node)\n            node = node.next\n"
    "    return result\n"
)


class BoundaryWhileBreakTests(unittest.TestCase):
    def test_parent_boundary_return_tail(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertIn("break", recovered)

    def test_return_value_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(
            verify(original, SOURCE.replace("return result", "return node"))
        )
