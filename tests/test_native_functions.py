"""Native function reconstruction must recompile exactly, without execution."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class NativeFunctionTests(unittest.TestCase):
    def test_straight_line_functions(self):
        samples = [
            "def add(a, b):\n    return a + b\n",
            "def f(a, /, b, *, key):\n    value = a * b\n    return value\n",
            "def f(*args, **kwargs):\n    return args\n",
            "def f():\n    'documentation'\n    return 42\n",
            "def f(a):\n    return len(a)\n",
            "def outer():\n    def inner(a):\n        return a * 2\n    return inner\n",
            "def f(a):\n    x = a\n",
            "def f(a, /, *args, key, **kwargs):\n    return key\n",
            "def add(a, b):\n    return a + b\nanswer = add(1, 2)\n",
        ]
        for source in samples:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_simple_default_round_trip(self):
        original = compile("def f(a=1):\n    return a\n", "fixture.py", "exec")
        self.assertTrue(verify(original, translate(original)))

    def test_read_only_closure_round_trip(self):
        original = compile(
            "def f(x):\n    def g():\n        return x\n    return g\n",
            "fixture.py",
            "exec",
        )
        self.assertTrue(verify(original, translate(original)))
