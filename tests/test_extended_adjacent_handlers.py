"""Out-of-line adjacent handlers may require extended backward jumps."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


def fixture():
    return (
        "def f(x):\n    try:\n        y = one(x)\n"
        "    except ValueError:\n        y = 1\n"
        + "".join("    value = " + str(i) + "\n" for i in range(180))
        + "    try:\n        y = two(y)\n    except TypeError:\n        y = 2\n"
        "    return y\n"
    )


class ExtendedAdjacentHandlerTests(unittest.TestCase):
    def test_extended_jump_and_continuation(self):
        original = compile(fixture(), "fixture.py", "exec", dont_inherit=True)
        items = list(dis.get_instructions(original.co_consts[0]))
        self.assertTrue(
            any(
                a.opname == "EXTENDED_ARG"
                and b.opname in {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
                for a, b in zip(items, items[1:], strict=False)
            )
        )
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
