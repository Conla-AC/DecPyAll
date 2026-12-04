"""Nested finalizer reduction is only accepted after exact recompilation."""

import dis
import types
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class FinallyTreeTests(unittest.TestCase):
    def test_many_sequential_regions_use_input_bound(self):
        source = (
            "def f(x):\n"
            + "".join(
                f"    try:\n        y = x + {index}\n"
                f"    finally:\n        print({index})\n"
                for index in range(65)
            )
            + "    return y\n"
        )
        self.check_roundtrips([source])

    def check_roundtrips(self, sources):
        for source in sources:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_two_and_three_levels(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        try:\n            y = 1 / x\n"
                    "        finally:\n            print(1)\n"
                    "    finally:\n        print(2)\n    return y\n"
                ),
                (
                    "def f(x):\n    try:\n        try:\n            try:\n"
                    "                y = 1 / x\n            finally:\n"
                    "                print(1)\n"
                    "        finally:\n            print(2)\n"
                    "    finally:\n        print(3)\n    return y\n"
                ),
            ]
        )

    def test_prefix_suffix_sequential_and_conditional_parent(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        a = 1\n        try:\n"
                    "            y = 1 / x\n        finally:\n            y += a\n"
                    "        z = y + 1\n    finally:\n        print(2)\n    return z\n"
                ),
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    finally:\n        print(1)\n    try:\n        z = y + 1\n"
                    "    finally:\n        print(2)\n    return z\n"
                ),
                (
                    "def f(x):\n    try:\n        try:\n            y = 1 / x\n"
                    "        finally:\n            y += 1\n    finally:\n"
                    "        if x:\n            print(1)\n        else:\n"
                    "            print(2)\n    return y\n"
                ),
            ]
        )

    def test_module_class_and_nonlocal(self):
        self.check_roundtrips(
            [
                (
                    "try:\n    try:\n        y = 1 / x\n"
                    "    finally:\n        print(1)\n"
                    "finally:\n    print(2)\nz = y + 1\n"
                ),
                (
                    "class C:\n    def f(self, x):\n        try:\n            try:\n"
                    "                y = 1 / x\n            finally:\n"
                    "                self.inner = x\n"
                    "        finally:\n            self.outer = x\n        return y\n"
                ),
                (
                    "def outer(seed):\n    def f(x):\n        nonlocal seed\n"
                    "        try:\n"
                    "            try:\n                seed = seed / x\n"
                    "            finally:\n                seed += 1\n"
                    "        finally:\n            seed += 2\n"
                    "        return seed\n    return f\n"
                ),
            ]
        )

    def test_unmodeled_inner_loop_not_silently_erased(self):
        source = (
            "def f(x):\n    try:\n        try:\n            return 1 / x\n"
            "        finally:\n            while x > 0:\n                x -= 1\n"
            "    finally:\n        print(2)\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        try:
            recovered = translate(original)
        except DecompilationError:
            return
        self.assertTrue(verify(original, recovered), recovered)

    def test_original_table_remains_required(self):
        source = (
            "try:\n    try:\n        y = 1 / x\n    finally:\n        print(1)\n"
            "finally:\n    print(2)\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered))
        self.assertFalse(verify(original.replace(co_exceptiontable=b""), recovered))

    def test_different_leaf_copies_rejected(self):
        source = (
            "def f(x):\n    try:\n        try:\n            y = 1 / x\n"
            "        finally:\n            y += 1\n"
            "    finally:\n        print(2)\n    return y\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        function = next(
            value for value in original.co_consts if isinstance(value, types.CodeType)
        )
        handler = min(
            entry.target
            for entry in dis.Bytecode(function).exception_entries
            if entry.depth == 0
        )
        operation = next(
            item
            for item in dis.get_instructions(function)
            if item.offset < handler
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
