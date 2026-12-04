"""Always-raising handlers retain implicit unwind rather than fabricated normal pops."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        y=one(x)\n    except ValueError:\n"
    "        raise TypeError(x)\n    return y\n"
)


class RaisingHandlerTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_terminal_raise_and_cause(self):
        self.check_source(SOURCE)
        self.check_source(
            SOURCE.replace("raise TypeError(x)", "raise TypeError(x) from None")
        )

    def test_raise_then_fallthrough_handler(self):
        self.check_source(
            SOURCE.replace(
                "    return y\n", "    except OSError:\n        y=2\n    return y\n"
            )
        )

    def test_bare_reraise(self):
        self.check_source(
            SOURCE.replace("except ValueError:", "except:").replace(
                "raise TypeError(x)", "raise"
            )
        )
