"""Structured branch recovery must retain exact executable fingerprints."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class NativeConditionalTests(unittest.TestCase):
    def test_conditions_and_joins(self):
        samples = [
            "def f(x):\n    if x:\n        return 1\n    return 2\n",
            "def f(x):\n    if not x:\n        return 1\n    return 2\n",
            "def f(x):\n    if x is None:\n        return 1\n    return 2\n",
            "def f(x):\n    if x is not None:\n        return 1\n    return 2\n",
            "def f(x):\n    if x > 3:\n        y = 1\n    y = 2\n    return y\n",
            (
                "def f(x):\n    if x:\n        y = 1\n    else:\n        y = 2\n  "
                "  return y\n"
            ),
            "if flag:\n    a = 1\nelse:\n    a = 2\n",
            "if flag:\n    a = 1\nelse:\n    a = 2\nb = a + 3\n",
            (
                "def f(x, y):\n    if x:\n        if y:\n            return 1\n  "
                "      else:\n            return 2\n    else:\n        return 3\n"
            ),
            (
                "def f(x):\n    if x == 1:\n        y = 4\n    elif x == 2:\n    "
                "    y = 5\n    else:\n        y = 6\n    return y + 1\n"
            ),
            "def f(x, y):\n    if x in y:\n        return x\n    return y\n",
            "def f(x, y):\n    if x is y:\n        return True\n    return False\n",
            "def f(x):\n    if x:\n        return -x\n    return ~x\n",
        ]
        for source in samples:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_terminal_conditional_expression_is_verified(self):
        source = "def f(x):\n    return 1 if x else 2\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_expression_stack_merge_not_silently_flattened(self):
        original = compile(
            "def f(x):\n    return 3 + (1 if x else 2)\n", "fixture.py", "exec"
        )
        self.assertTrue(verify(original, translate(original)))

    def test_optimizer_duplicated_assignment_is_verified(self):
        source = "def f(x):\n    y = 1 if x else 2\n    return y\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_loop_retains_its_backedge(self):
        source = "def f(x):\n    while x:\n        x = x - 1\n    return x\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
