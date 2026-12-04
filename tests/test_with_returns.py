"""With return values are evaluated before exit; suppressed exceptions fall through."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(cm,x):\n    with cm as value:\n        return value+x\n"


class WithReturnTests(unittest.TestCase):
    def test_held_return(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_suppressed_fallback(self):
        source = SOURCE + "    return fallback()\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("fallback()"), 1)

    def test_body_call_evaluated_once(self):
        source = SOURCE.replace("value+x", "produce(value,x)")
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("produce(value, x)"), 1)
