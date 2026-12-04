"""Normal pending returns and handler fallthrough use distinct cleanup copies."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        return 1 / x\n"
    "    except ZeroDivisionError as err:\n        y = str(err)\n"
    "    finally:\n        print(x)\n    return y\n"
)


class MixedNormalReturnTests(unittest.TestCase):
    def test_wrong_shared_cleanup_join_rejected(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        child = original.co_consts[0]
        jump = next(
            i for i in dis.get_instructions(child) if i.opname == "JUMP_FORWARD"
        )
        code = bytearray(child.co_code)
        code[jump.offset + 1] += 1
        constants = (child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        with self.assertRaises(DecompilationError):
            translate(original.replace(co_consts=constants))

    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_handler_join(self):
        self.check_source(SOURCE)

    def test_returning_and_joining_handlers(self):
        self.check_source(
            SOURCE.replace(
                "    finally:\n",
                "    except TypeError as other:\n        return str(other)\n"
                "    finally:\n",
            )
        )

    def test_constant_normal_return(self):
        self.check_source(SOURCE.replace("return 1 / x", "x = 1 / x\n        return 1"))

    def test_mutation(self):
        self.check_source(SOURCE.replace("print(x)", "x += 1"))
