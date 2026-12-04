"""Assertion message evaluation and dedicated opcodes must recompile exactly."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class AssertionTests(unittest.TestCase):
    def test_plain_and_message(self):
        for statement in [
            "assert x",
            "assert not x",
            "assert not x, message()",
            "assert x, 'bad'",
            "assert x, message()",
            "assert x is not None, sink(key=1)",
        ]:
            with self.subTest(statement=statement):
                original = compile(
                    "def f(x):\n    " + statement + "\n    return x\n",
                    "fixture.py",
                    "exec",
                    dont_inherit=True,
                )
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)
                self.assertIn("assert ", recovered)

    def test_wrong_message_not_equivalent(self):
        source = "def f(x):\n    assert x, 'first'\n    return x\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, source.replace("'first'", "'second'")))
