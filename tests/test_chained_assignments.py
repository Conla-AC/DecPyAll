"""Chain assignments preserve one RHS evaluation and left-to-right stores."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "a = b = value()\n"


class ChainedAssignmentTests(unittest.TestCase):
    def test_module_chain(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("value()"), 1)

    def test_local_three_targets(self):
        source = "def f():\n    a = b = c = value()\n    return (a,b,c)\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_repeated_evaluation_not_equivalent(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, "a = value()\nb = value()\n"))
