"""Coroutine await framing preserves sender, throw cleanup and suspended values."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "async def f(x):\n    return await x\n"


class CoroutineTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_basic_and_sequential_await(self):
        self.check_source(SOURCE)
        self.check_source(
            "async def f(x,y):\n    a=await x\n    b=await y\n    return (a,b)\n"
        )

    def test_await_with_call_prefix(self):
        self.check_source("async def f(x):\n    return sink(await x)\n")

    def test_wrapper_required(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        child = original.co_consts[0].replace(co_exceptiontable=b"")
        changed = original.replace(co_consts=(child,) + original.co_consts[1:])
        self.assertFalse(verify(changed, recovered))
