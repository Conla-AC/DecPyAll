"""A first string constant is not necessarily a function docstring."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class DocstringFlagTests(unittest.TestCase):
    def test_string_constant_without_docstring(self):
        source = "def f():\n    return sink(name='ascii')\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertNotIn("\n    'ascii'\n", recovered)

    def test_real_docstring_preserved(self):
        source = "def f():\n    'actual documentation'\n    return sink(name='ascii')\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertIn("'actual documentation'", recovered)
