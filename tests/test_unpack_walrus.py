"""Unpacking and assignment expressions preserve evaluation and binding structure."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f():\n    a,b = produce()\n    return (a,b)\n"


class UnpackWalrusTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        return recovered

    def test_flat_unpack(self):
        self.check_source(SOURCE)
        self.check_source("a,b,c = produce()\n")

    def test_walrus_none_condition(self):
        source = (
            "def f():\n    if (result := produce()) is not None:\n"
            "        return result\n"
        )
        recovered = self.check_source(source)
        self.assertEqual(recovered.count("produce()"), 1)

    def test_walrus_argument(self):
        self.check_source("def f():\n    return sink(result := produce())\n")
