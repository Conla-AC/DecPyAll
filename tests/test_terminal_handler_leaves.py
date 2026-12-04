"""Terminal except leaves must not truncate enclosing loops."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    while ready():\n        try:\n            one(x)\n"
    "        except:\n            cleanup()\n            raise\n    return x\n"
)


class TerminalHandlerLeafTests(unittest.TestCase):
    def test_loop_owner(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_typed_handler(self):
        source = SOURCE.replace("except:", "except ValueError:")
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
