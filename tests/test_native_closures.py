"""Closure cell identities and nonlocal stores must survive recompilation."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class NativeClosureTests(unittest.TestCase):
    def test_closure_and_nonlocal_roundtrips(self):
        samples = [
            (
                "def outer(x):\n    def inner(y):\n        return x + y\n    ret"
                "urn inner\n"
            ),
            (
                "def outer(x):\n    def inner(y=2):\n        nonlocal x\n       "
                " x += y\n        return x\n    return inner\n"
            ),
            (
                "def outer(a, z):\n    def inner(x=1, *, y=2):\n        return "
                "z + a + x + y\n    return inner\n"
            ),
            (
                "def outer(x):\n    def middle():\n        def inner():\n       "
                "     return x\n        return inner\n    return middle\n"
            ),
            (
                "def outer(x):\n    def inner():\n        nonlocal x\n        de"
                "l x\n    return inner\n"
            ),
            "def f(x):\n    global state\n    state = x\n    return state\n",
        ]
        for source in samples:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)
