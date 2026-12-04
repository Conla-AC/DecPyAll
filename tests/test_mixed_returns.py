"""Pending return values stay before alias erasure and finalizer execution."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        return 1 / x\n"
    "    except ZeroDivisionError as err:\n        return str(err)\n"
    "    finally:\n        print(x)\n"
)


class MixedReturnTests(unittest.TestCase):
    def test_constant_return_with_alias(self):
        self.check_source(
            SOURCE.replace("return 1 / x", "x = 1 / x\n        return 1").replace(
                "return str(err)", "return None"
            )
        )

    def test_constant_and_computed_returns(self):
        self.check_source(SOURCE.replace("return str(err)", "return -1"))
        self.check_source(SOURCE.replace("return 1 / x", "x = 1 / x\n        return 2"))

    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        return recovered

    def test_alias_and_multiple_handlers(self):
        self.check_source(SOURCE)
        self.check_source(
            SOURCE.replace(
                "    finally:\n",
                "    except TypeError as other:\n        return str(other)\n"
                "    finally:\n",
            )
        )

    def test_mutation_does_not_move_expression(self):
        source = SOURCE.replace("print(x)", "x += 1")
        recovered = self.check_source(source)
        self.assertEqual(recovered.count("return "), 2)
        self.assertEqual(recovered.count("str(err)"), 1)
        self.assertLess(recovered.index("return (1 / x)"), recovered.index("finally:"))

    def test_unbound_handler_return(self):
        self.check_source(SOURCE.replace(" as err", "").replace("str(err)", "x"))

    def test_handler_cleanup_mismatch_rejected(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        child = original.co_consts[0]
        prints = [
            i
            for i in dis.get_instructions(child)
            if i.opname == "LOAD_GLOBAL" and i.argval == "print"
        ]
        self.assertEqual(len(prints), 3)
        code = bytearray(child.co_code)
        # Change only the handled-return cleanup call, not either other copy.
        code[prints[1].offset + 1] ^= 1
        constants = (child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        with self.assertRaises(DecompilationError):
            translate(original.replace(co_consts=constants))
