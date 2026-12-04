"""Extended jump encoding is not an extra handler continuation operation."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


def fixture():
    # Large post-loop code places the out-of-line handler far from the loop.
    return (
        "def f(xs):\n    for x in xs:\n        try:\n            print(x)\n"
        "        except ValueError:\n            pass\n"
        + "".join("    value = " + str(i) + "\n" for i in range(180))
        + "    return value\n"
    )


class ExtendedLoopHandlerTests(unittest.TestCase):
    def test_extended_handler_jump(self):
        original = compile(fixture(), "fixture.py", "exec", dont_inherit=True)
        items = list(dis.get_instructions(original.co_consts[0]))
        self.assertTrue(
            any(
                a.opname == "EXTENDED_ARG" and b.opname == "JUMP_BACKWARD"
                for a, b in zip(items, items[1:], strict=False)
            )
        )
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
