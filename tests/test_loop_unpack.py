"""Unpacked loop targets preserve target count and fused store boundaries."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(xs):\n    for a,b in xs:\n        print(a,b)\n"


class LoopUnpackTests(unittest.TestCase):
    def test_pair_binding(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_single_and_three(self):
        for source in [
            "def f(xs):\n    for a, in xs:\n        print(a)\n",
            "def f(xs):\n    for a,b,c in xs:\n        print(a,b,c)\n",
        ]:
            original = compile(source, "fixture.py", "exec", dont_inherit=True)
            self.assertTrue(verify(original, translate(original)))
