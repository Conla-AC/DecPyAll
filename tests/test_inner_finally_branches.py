"""Conditional child finalizers must preserve all parent continuation copies."""

import dis
import types
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class InnerFinallyBranchTests(unittest.TestCase):
    def check_roundtrips(self, sources):
        for source in sources:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_fallthrough_and_parent_statements(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        try:\n            y = 1 / x\n"
                    "        finally:\n            if x:\n                y += 1\n"
                    "            else:\n                y -= 1\n"
                    "        z = y + 1\n    finally:\n        print(2)\n    return z\n"
                ),
            ]
        )

    def test_return_raise_and_three_layers(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        try:\n            return 1 / x\n"
                    "        finally:\n            if x:\n                print(1)\n"
                    "    finally:\n        if x:\n            print(2)\n"
                    "        else:\n            print(3)\n"
                ),
                (
                    "def f(x):\n    try:\n        try:\n      "
                    "      raise ValueError(x)\n"
                    "        finally:\n            if x:\n                print(1)\n"
                    "    finally:\n        print(2)\n"
                ),
                (
                    "def f(x):\n    try:\n        try:\n            try:\n"
                    "                return 1 / x\n         "
                    "   finally:\n                if x:\n"
                    "                    print(1)\n        f"
                    "inally:\n            print(2)\n"
                    "    finally:\n        print(3)\n"
                ),
            ]
        )

    def test_class_and_nonlocal(self):
        self.check_roundtrips(
            [
                (
                    "class C:\n    def f(self, x):\n        try:\n            try:\n"
                    "                y = 1 / x\n            "
                    "finally:\n                if x:\n"
                    "                    self.value = x\n"
                    "        finally:\n            self.outer = x\n        return y\n"
                ),
                (
                    "def outer(seed):\n    def f(x):\n       "
                    " nonlocal seed\n        try:\n"
                    "            try:\n                return seed / x\n"
                    "            finally:\n                i"
                    "f x:\n                    seed += 1\n"
                    "                else:\n                    seed -= 1\n"
                    "        finally:\n            seed += 2\n    return f\n"
                ),
            ]
        )

    def test_unequal_child_copies_rejected(self):
        source = (
            "def f(x):\n    try:\n        try:\n            y = 1 / x\n"
            "        finally:\n            if x:\n                y += 1\n"
            "            else:\n                y -= 1\n"
            "    finally:\n        print(2)\n    return y\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        function = next(
            value for value in original.co_consts if isinstance(value, types.CodeType)
        )
        first_handler = min(
            entry.target
            for entry in dis.Bytecode(function).exception_entries
            if entry.depth == 0
        )
        operation = next(
            item
            for item in dis.get_instructions(function)
            if item.offset < first_handler
            and item.opname == "BINARY_OP"
            and item.argrepr == "+="
        )
        changed = bytearray(function.co_code)
        changed[operation.offset + 1] = 23
        tampered = function.replace(co_code=bytes(changed))
        module = original.replace(
            co_consts=tuple(
                tampered if value is function else value for value in original.co_consts
            )
        )
        with self.assertRaises(DecompilationError):
            translate(module)

    def test_raw_table_not_replaced_by_projection(self):
        source = (
            "def f(x):\n    try:\n        try:\n            return 1 / x\n"
            "        finally:\n            if x:\n                print(1)\n"
            "    finally:\n        print(2)\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        function = original.co_consts[0]
        changed = function.replace(co_exceptiontable=b"")
        tampered = original.replace(co_consts=(changed, *original.co_consts[1:]))
        self.assertFalse(verify(tampered, recovered))
