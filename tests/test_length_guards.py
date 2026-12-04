"""Length and None guards keep subscript evaluation on the guarded path."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(a,b):\n    if not valid(a) or "
    "(len(b)>4 and b[4] is not None and not valid(b[4])):\n"
    "        raise ValueError(b)\n    return a\n"
)


class LengthGuardTests(unittest.TestCase):
    def test_terminal_length_guard(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_multiple_length_guards(self):
        source = SOURCE.replace(
            "(len(b)>4 and b[4] is not None and not valid(b[4]))",
            "(len(b)>4 and b[4] is not None and not valid(b[4])) or "
            "(len(b)>5 and b[5] is not None and not valid(b[5]))",
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_threshold_not_interchangeable(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, SOURCE.replace("len(b)>4", "len(b)>3")))
