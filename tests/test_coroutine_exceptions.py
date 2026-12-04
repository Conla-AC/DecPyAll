"""User exception regions compose with verified await leaves, not discarded tables."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "async def f(x):\n    try:\n        y=await x\n"
    "    except ValueError:\n        y=1\n"
    "    return y\n"
)


class CoroutineExceptionTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_try_except_await(self):
        self.check_source(SOURCE)

    def test_handler_await(self):
        self.check_source(SOURCE.replace("y=1", "y=await fallback()"))

    def test_finally_await(self):
        self.check_source(
            "async def f(x,y):\n    try:\n        result=await x\n"
            "    finally:\n        await y\n    return result\n"
        )

    def test_user_handler_type_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("ValueError", "TypeError")))
