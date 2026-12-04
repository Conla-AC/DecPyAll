"""Function decorator syntax retains evaluation and reverse application order."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "@outer()\n@inner\ndef f(x=1):\n    return x\n"


class DecoratorTests(unittest.TestCase):
    def test_stacked_decorators(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertLess(recovered.index("@outer()"), recovered.index("@inner"))

    def test_decorated_method(self):
        source = "class C:\n    @property\n    def value(self):\n        return 1\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_wrong_order_fails(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(
            verify(original, SOURCE.replace("@outer()\n@inner", "@inner\n@outer()"))
        )
