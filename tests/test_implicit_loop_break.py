"""Duplicated implicit None exits retain original loop break layout."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(xs):\n    while xs:\n        x=xs.pop()\n        if not x.done():\n"
    "            x.finish(None)\n            break\n"
)


class ImplicitLoopBreakTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_implicit_end(self):
        self.check_source(SOURCE)

    def test_explicit_return_still_matches(self):
        source = SOURCE + "    return None\n"
        self.check_source(source)
