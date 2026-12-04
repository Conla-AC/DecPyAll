"""Method syntax preserves target descriptor binding without executing it."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class MethodCallTests(unittest.TestCase):
    def test_method_arguments_and_owner(self):
        for expression in [
            "x.encode(errors='strict')",
            "x.read()",
            "owner().method(left(), flag=right())",
            "x.first().second(key=1)",
        ]:
            with self.subTest(expression=expression):
                original = compile(
                    "def f(x):\n    return " + expression + "\n",
                    "fixture.py",
                    "exec",
                    dont_inherit=True,
                )
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_method_is_not_unbound_call(self):
        source = "def f(x):\n    return x.method(1)\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, source.replace("x.method(1)", "method(x,1)")))
