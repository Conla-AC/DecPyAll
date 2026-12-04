"""Compiler chunked large dictionary literals retain order and constants."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class LargeDictTests(unittest.TestCase):
    def test_chunked_literals(self):
        for count in [17, 100, 300]:
            source = (
                "table = {"
                + ", ".join(repr(str(i)) + ": " + str(i) for i in range(count))
                + "}\n"
            )
            with self.subTest(count=count):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertTrue(verify(original, translate(original)))

    def test_literal_key_content(self):
        source = (
            "table = {"
            + ", ".join(
                repr("key'" + str(i)) + ": value(" + str(i) + ")" for i in range(30)
            )
            + "}\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
