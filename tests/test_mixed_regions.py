"""Compile-only proof for flat handlers enclosed by a finalizer."""

import dis
import types
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n"
    "    try:\n"
    "        y = 1 / x\n"
    "    except ZeroDivisionError:\n"
    "        y = 0\n"
    "    finally:\n"
    "        print(x)\n"
    "    return y\n"
)


class MixedRegionTests(unittest.TestCase):
    def test_alias_exceptional_clear_mismatch_rejected(self):
        source = SOURCE.replace(
            "except ZeroDivisionError:", "except ZeroDivisionError as err:"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        child = original.co_consts[0]
        deletes = [i for i in dis.get_instructions(child) if i.opname == "DELETE_FAST"]
        self.assertEqual(len(deletes), 2)
        code = bytearray(child.co_code)
        code[deletes[-1].offset + 1] = 1
        constants = (child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        with self.assertRaises(DecompilationError):
            translate(original.replace(co_consts=constants))

    def test_alias_clear_on_both_exits(self):
        source = SOURCE.replace(
            "except ZeroDivisionError:", "except ZeroDivisionError as err:"
        )
        source = source.replace("y = 0", "y = str(err)")
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertIn("as err:", recovered)

    def test_multiple_aliases(self):
        source = SOURCE.replace(
            "    finally:\n",
            "    except TypeError as other:\n        y = str(other)\n    finally:\n",
        ).replace("except ZeroDivisionError:", "except ZeroDivisionError as err:")
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_different_normal_cleanup_rejected(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        child = original.co_consts[0]
        items = list(dis.get_instructions(child))
        call = next(i for i, item in enumerate(items) if item.argval == "print")
        load = items[call + 1]
        self.assertIn(load.opname, {"LOAD_FAST", "LOAD_FAST_BORROW"})
        code = bytearray(child.co_code)
        code[load.offset + 1] = 1
        constants = (child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        with self.assertRaises(DecompilationError):
            translate(original.replace(co_consts=constants))

    def test_handler_finalizer(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertIn("finally:", recovered)

    def test_multiple_handlers(self):
        source = SOURCE.replace(
            "    finally:\n",
            "    except TypeError:\n        y = 2\n    finally:\n",
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_original_raw_table_is_required(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        constants = tuple(
            c.replace(co_exceptiontable=b"") if isinstance(c, types.CodeType) else c
            for c in original.co_consts
        )
        self.assertFalse(verify(original.replace(co_consts=constants), recovered))
