"""Slice operands and folded slice constants retain exact target structure."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import constant_key, verify

SOURCE = "def f(x):\n    return x[1:3:2]\n"


class SliceTests(unittest.TestCase):
    def test_read_forms(self):
        for expression in [
            "x[:2]",
            "x[1:]",
            "x[::2]",
            "x[1:3:2]",
            "owner()[start():stop():step()]",
        ]:
            with self.subTest(expression=expression):
                original = compile(
                    "def f(x):\n    return " + expression + "\n",
                    "fixture.py",
                    "exec",
                    dont_inherit=True,
                )
                self.assertTrue(verify(original, translate(original)))

    def test_store_order(self):
        for source in [
            "def f(x):\n    x[1:3] = values()\n",
            "def f(x):\n    owner()[start():stop():step()] = values()\n",
        ]:
            original = compile(source, "fixture.py", "exec", dont_inherit=True)
            self.assertTrue(verify(original, translate(original)))

    def test_slice_constant_identity(self):
        self.assertNotEqual(
            constant_key(slice(1, 3, 2)), constant_key(slice(1, 3, None))
        )
        self.assertNotEqual(
            constant_key(slice(True, 3, 2)), constant_key(slice(1, 3, 2))
        )
