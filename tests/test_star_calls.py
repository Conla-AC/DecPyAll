"""Star-call arguments retain evaluation order and mapping expansion."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class StarCallTests(unittest.TestCase):
    def test_expansion(self):
        for expression in [
            "sink(*args)",
            "sink(*args, **keywords)",
            "factory()(*values(), **options())",
        ]:
            with self.subTest(expression=expression):
                original = compile(
                    "def f(args,keywords):\n    return " + expression + "\n",
                    "fixture.py",
                    "exec",
                    dont_inherit=True,
                )
                self.assertTrue(verify(original, translate(original)))
