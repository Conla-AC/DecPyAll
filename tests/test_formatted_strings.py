"""Formatted text must preserve conversions, spec evaluation and constants."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = 'def f(x,w):\n    return f"a{x!r:>{w}}b"\n'


class FormattedStringTests(unittest.TestCase):
    def test_conversion_and_dynamic_spec(self):
        for expression in [
            'f"a{x!r:>{w}}b"',
            'f"{x!s}{x!a}"',
            'f"{{literal}} {x}"',
            'f"{value():{width()}}"',
        ]:
            with self.subTest(expression=expression):
                original = compile(
                    "def f(x,w):\n    return " + expression + "\n",
                    "fixture.py",
                    "exec",
                    dont_inherit=True,
                )
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_conversion_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("!r", "!s")))
