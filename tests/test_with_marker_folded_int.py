"""Compiler marker splits and retained folding operands are exact proof inputs."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(cm,x):\n    with cm:\n        return produce() if x else None\n"


class WithMarkerFoldedIntTests(unittest.TestCase):
    def test_split_with_return_expression(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_retained_integer_folding_operand(self):
        source = (
            "def f(v,xs):\n    result=32 if v==(2**31-1) else 64\n"
            "    return (xs[2],result)\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_plain_large_integer(self):
        source = "def f():\n    return 2147483647\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
