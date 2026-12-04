"""Shared failure and success destinations preserve None guard grouping."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(a,b):\n    if not valid(a) or (b is not None and not valid(b)):\n"
    "        raise ValueError(b)\n    return a\n"
)


class ComposedGuardTests(unittest.TestCase):
    def test_terminal_none_guard(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("valid(a)"), 1)
        self.assertEqual(recovered.count("valid(b)"), 1)

    def test_multiple_shared_failure_guards(self):
        source = SOURCE.replace("f(a,b)", "f(a,b,c)").replace(
            "(b is not None and not valid(b))",
            "(b is not None and not valid(b)) or (c is not None and not valid(c))",
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
