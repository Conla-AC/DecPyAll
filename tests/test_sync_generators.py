"""Synchronous yield preserves resume values, flags and implicit exception table."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(x):\n    y = yield x\n    return y\n"


class SyncGeneratorTests(unittest.TestCase):
    def test_send_value(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_loop_and_conditional_yields(self):
        for source in [
            "def f(xs):\n    for x in xs:\n        yield x\n",
            "def f(x):\n    if x:\n        yield x\n    return 1\n",
        ]:
            original = compile(source, "fixture.py", "exec", dont_inherit=True)
            self.assertTrue(verify(original, translate(original)))

    def test_wrapper_table_required(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        child = original.co_consts[0].replace(co_exceptiontable=b"")
        changed = original.replace(co_consts=(child,) + original.co_consts[1:])
        self.assertFalse(verify(changed, recovered))
