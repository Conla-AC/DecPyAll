"""Else returns and post-except fallback returns have different protection."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(obj):\n    try:\n        method = obj.method\n"
    "    except AttributeError:\n        pass\n"
    "    else:\n        return method()\n    return obj.fallback\n"
)


class SeparateExceptionReturnTests(unittest.TestCase):
    def test_normal_and_fallback_returns(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_fallback_not_moved_inside_handler(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        wrong = SOURCE.replace("        pass", "        return obj.fallback").replace(
            "\n    return obj.fallback", ""
        )
        self.assertFalse(verify(original, wrong))
