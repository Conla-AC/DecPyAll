"""Line-sensitive fused local loads must survive recompilation."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(a,b):\n    return [a,\n            b]\n"


class ListLineLayoutTests(unittest.TestCase):
    def test_separate_local_loads(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_fused_local_loads(self):
        source = "def f(a,b):\n    return [a,b]\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
