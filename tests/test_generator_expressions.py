"""Generator expressions preserve outer iterator timing and inner frame structure."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(xs):\n    return sink(x+1 for x in xs)\n"


class GeneratorExpressionTests(unittest.TestCase):
    def test_single_iterator(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_tuple_target_filter_and_format(self):
        source = "def f(xs):\n    return sink(f'{a}={b!r}' for a,b in xs if a)\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_closure_and_outer_call(self):
        source = "def f(offset):\n    return sink(x+offset for x in make())\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("make()"), 1)
