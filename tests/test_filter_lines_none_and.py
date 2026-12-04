"""Filter line layout and None conjunction exits retain target code structure."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(a,b):\n    if a() and b is not None and b.closed():\n        return\n"
    "    print(b)\n"
)


class FilterLinesNoneAndTests(unittest.TestCase):
    def test_multiline_dictionary_values(self):
        source = (
            "def f(a,b):\n    result={'a': a,\n            'b': b}\n    return result\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_generator_split_wrapper(self):
        source = (
            "def f(x):\n    if x:\n        yield x\n"
            "    if not x:\n        raise RuntimeError('empty')\n    return x\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_none_conjunction(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_multiline_comprehension(self):
        source = (
            "def f(xs,fn):\n    result=[(a,b)\n            for a,b in xs\n"
            "            if a!=fn]\n    return result\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_wrong_none_polarity(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("is not None", "is None")))
