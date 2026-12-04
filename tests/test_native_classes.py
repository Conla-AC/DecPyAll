"""Class reconstruction preserves executable structure, including method bodies."""

import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class NativeClassTests(unittest.TestCase):
    def test_basic_class_roundtrips(self):
        samples = [
            "\n\nclass C:\n    x = 1\n",
            "a = 1\n\n\nclass C:\n    x = 1\n",
            "def outer():\n\n    class C:\n        x = 1\n    return C\n",
            "class C:\n    x = 1\n",
            "class C:\n    x = 1\n    def f(self, y=2):\n        return self.x + y\n",
            "class C:\n    def __init__(self, x):\n        self.x = x\n",
            "class C(Base):\n    def value(self):\n        return 42\n",
            (
                "class C:\n    'documentation'\n    def f(self):\n        'metho"
                "d documentation'\n        return 1\n"
            ),
        ]
        for source in samples:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_metaclass_not_silently_dropped(self):
        with self.assertRaises(DecompilationError):
            translate(compile("class C(metaclass=M):\n    x=1\n", "fixture.py", "exec"))
