"""Context-manager fallthrough and suppression exits must recompile exactly."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "def f(cm,x):\n    with cm as value:\n        x=value+x\n    return x\n"


class WithRegionTests(unittest.TestCase):
    def test_alias(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_conditional_manager_body(self):
        source = (
            "def f(x):\n    if x is None:\n        with lock:\n"
            "            if enabled:\n"
            "                x = value()\n    return x\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_manager_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("with cm", "with other")))
