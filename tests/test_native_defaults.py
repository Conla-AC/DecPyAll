"""Definition-time expressions must retain order and exact compiler structure."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class NativeDefaultTests(unittest.TestCase):
    def check_roundtrips(self, samples):
        for source in samples:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_constant_defaults(self):
        self.check_roundtrips(
            [
                "def f(a=1, b=2, *, c=3):\n    return a + b + c\n",
                "def f(a=1, /, b=2, *, required, c=None):\n    return c\n",
                "def f(*args, a='hello', b=(), **kwargs):\n    return a\n",
                "def f(a=(1, 2), b=b'bytes'):\n    return a\n",
            ]
        )

    def test_definition_time_evaluation_order(self):
        self.check_roundtrips(
            [
                "def f(a=first(), b=second(), *, c=third()):\n    return a\n",
                (
                    "def outer(x):\n    def inner(y=x):\n        return y\n    retur"
                    "n inner\n"
                ),
                "def f(a=[], *, b={}):\n    return a\n",
                "def f(a=(factory(), 2)):\n    return a\n",
            ]
        )

    def test_annotations_roundtrip(self):
        self.check_roundtrips(["def f(a: int = 1):\n    return a\n"])
