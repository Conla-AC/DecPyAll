"""All conditional cleanup copies must have corresponding control flow."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        y = 1 / x\n"
    "    except ZeroDivisionError:\n        y = 0\n"
    "    finally:\n        if x:\n            y += 1\n"
    "        else:\n            y -= 1\n    return y\n"
)


class MixedConditionalFinallyTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_both_cleanup_arms(self):
        self.check_source(SOURCE)

    def test_aliases_and_else(self):
        self.check_source(
            SOURCE.replace(
                "except ZeroDivisionError:", "except ZeroDivisionError as err:"
            ).replace("    finally:\n", "    else:\n        y += 3\n    finally:\n")
        )

    def test_one_cleanup_arm(self):
        self.check_source(SOURCE.replace("        else:\n            y -= 1\n", ""))

    def test_copy_operation_mismatch_rejected(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        child = original.co_consts[0]
        operation = next(
            i
            for i in dis.get_instructions(child)
            if i.opname == "BINARY_OP" and i.arg == 13
        )
        code = bytearray(child.co_code)
        code[operation.offset + 1] = 23
        constants = (child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        with self.assertRaises(DecompilationError):
            translate(original.replace(co_consts=constants))
