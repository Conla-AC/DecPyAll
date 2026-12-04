"""Conditional try return may cross into an unprotected implicit None exit."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        y = one()\n        if x:\n            return two(y)\n"
    "    except ValueError:\n        pass\n"
)


class ConditionalTryReturnTests(unittest.TestCase):
    def test_conditional_return_and_implicit_none(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_import_and_method_inside_try(self):
        source = (
            "def f(x):\n    try:\n        import package\n        y = package.value()\n"
            "        if x == y:\n            return package.other()\n"
            "    except ImportError:\n        pass\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
