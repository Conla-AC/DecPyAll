"""Conditional cleanup preserves the pending value on every return arm."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        return 1 / x\n"
    "    except ZeroDivisionError as err:\n        return str(err)\n"
    "    finally:\n        if x:\n            x += 1\n"
    "        else:\n            x -= 1\n"
)


class MixedConditionalReturnTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_pending_return_and_mutation(self):
        self.check_source(SOURCE)

    def test_multiple_aliases_and_one_arm(self):
        self.check_source(
            SOURCE.replace(
                "    finally:\n",
                "    except TypeError as other:\n        return str(other)\n"
                "    finally:\n",
            ).replace("        else:\n            x -= 1\n", "")
        )

    def test_else_return(self):
        self.check_source(
            SOURCE.replace("return 1 / x", "y = 1 / x").replace(
                "    finally:\n", "    else:\n        return y + 1\n    finally:\n"
            )
        )

    def test_handled_cleanup_mismatch_rejected(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        child = original.co_consts[0]
        operations = [
            i
            for i in dis.get_instructions(child)
            if i.opname == "BINARY_OP" and i.arg == 13
        ]
        self.assertEqual(len(operations), 3)
        code = bytearray(child.co_code)
        code[operations[1].offset + 1] = 23
        constants = (child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        with self.assertRaises(DecompilationError):
            translate(original.replace(co_consts=constants))
