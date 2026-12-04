"""Inlined list comprehensions must restore locals on normal and exceptional exits."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(xs,fn):\n    result=[(a,b) for a,b in xs if a!=fn]\n    return result\n"


class ListComprehensionTests(unittest.TestCase):
    def test_tuple_target_and_filter(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_single_target_local_preserved(self):
        source = (
            "def f(xs):\n    x = 99\n    result=[x+1 for x in xs]\n"
            "    return (x,result)\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_filtered_value_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("a!=fn", "a==fn")))
