"""Conditional finalizers require matching graphs and identical raw fingerprints."""

import dis
import types
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class FinallyBranchTests(unittest.TestCase):
    def check_roundtrips(self, sources):
        for source in sources:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_if_else_and_elif_finalizers(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    finally:\n        if x:\n            print(x)\n    return y\n"
                ),
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    finally:\n        if x:\n            y += 1\n"
                    "        else:\n            y -= 1\n    return y\n"
                ),
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    finally:\n        if x > 2:\n            y += 2\n"
                    "        elif x > 1:\n            y += 1\n"
                    "        else:\n            y -= 1\n    return y\n"
                ),
            ]
        )

    def test_pending_return_before_conditional_cleanup(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        return 1 / x\n"
                    "    finally:\n        if x:\n            print(x)\n"
                ),
                (
                    "def f(x):\n    try:\n        return x\n"
                    "    finally:\n        if x:\n            x += 1\n"
                    "        else:\n            x -= 1\n"
                ),
            ]
        )

    def test_common_continuation_after_branches(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        y = 1 / x\n"
                    "    finally:\n        if x:\n            y += 1\n"
                    "        else:\n            y -= 1\n"
                    "    print(y)\n    if y > 0:\n        return y\n    return -y\n"
                ),
            ]
        )

    def test_module_and_nonlocal_scope(self):
        self.check_roundtrips(
            [
                "try:\n    y = 1 / x\nfinally:\n    if x:\n        print(x)\n"
                "z = y + 1\n",
                (
                    "def outer(seed):\n    def f(x):\n        nonlocal seed\n"
                    "        try:\n            seed = seed / x\n"
                    "        finally:\n            if x:\n                seed += 1\n"
                    "            else:\n                seed -= 1\n"
                    "        return seed\n    return f\n"
                ),
                (
                    "class C:\n    def f(self, x):\n        try:\n"
                    "            y = 1 / x\n        finally:\n            if x:\n"
                    "                self.value = x\n        return y\n"
                ),
            ]
        )

    def test_different_normal_and_exceptional_copies_are_rejected(self):
        source = (
            "def f(x):\n    try:\n        y = 1 / x\n"
            "    finally:\n        if x:\n            y += 1\n"
            "        else:\n            y -= 1\n    return y\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        function = next(
            value for value in original.co_consts if isinstance(value, types.CodeType)
        )
        handler = next(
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
        changed[operation.offset + 1] = 23  # -= instead of += in the normal copy only.
        tampered = function.replace(co_code=bytes(changed))
        module = original.replace(
            co_consts=tuple(
                tampered if value is function else value for value in original.co_consts
            )
        )
        with self.assertRaises(DecompilationError):
            translate(module)
