"""Augmented attributes evaluate their owner once and retain in-place opcode."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify

SOURCE = "def f():\n    owner().value += operand()\n"


class AttributeAugmentTests(unittest.TestCase):
    def test_owner_once(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("owner()"), 1)

    def test_private_attribute(self):
        source = "class C:\n    def f(self):\n        self.__value -= 1\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_wrong_store_target_rejected(self):
        original = compile("def f(x):\n    x.value += x.other\n", "fixture.py", "exec")
        child = original.co_consts[0]
        store = next(i for i in dis.get_instructions(child) if i.opname == "STORE_ATTR")
        code = bytearray(child.co_code)
        code[store.offset + 1] = child.co_names.index("other")
        changed = original.replace(
            co_consts=(child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        )
        with self.assertRaises(DecompilationError):
            translate(changed)
