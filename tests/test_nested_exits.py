"""Pending exits across nested finalizers retain evaluation and unwind order."""

import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class NestedExitTests(unittest.TestCase):
    def check_roundtrips(self, sources):
        for source in sources:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_two_and_three_return_layers(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        try:\n            return 1 / x\n"
                    "        finally:\n            print(1)\n"
                    "    finally:\n        print(2)\n"
                ),
                (
                    "def f(x):\n    try:\n        try:\n            try:\n"
                    "                return 1 / x\n         "
                    "   finally:\n                print(1)\n"
                    "        finally:\n            print(2)\n"
                    "    finally:\n        print(3)\n"
                ),
            ]
        )

    def test_value_is_evaluated_before_mutation(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        try:\n            return x\n"
                    "        finally:\n            x += 1\n  "
                    "  finally:\n        x += 2\n"
                ),
                (
                    "class C:\n    def f(self, x):\n        try:\n            try:\n"
                    "                return self.value\n    "
                    "        finally:\n                self."
                    "value = x\n"
                    "        finally:\n            self.value = x + 1\n"
                ),
            ]
        )

    def test_prefix_nonlocal_and_conditional_parent(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        a = 1\n        try:\n"
                    "            y = x + a\n            return y\n"
                    "        finally:\n            y += 1\n  "
                    "  finally:\n        print(x)\n"
                ),
                (
                    "def outer(seed):\n    def f(x):\n       "
                    " nonlocal seed\n        try:\n"
                    "            try:\n                return seed / x\n"
                    "            finally:\n                seed += 1\n"
                    "        finally:\n            seed += 2\n    return f\n"
                ),
                (
                    "def f(x):\n    try:\n        try:\n            return 1 / x\n"
                    "        finally:\n            print(1)\n"
                    "    finally:\n        if x:\n"
                    "            print(2)\n        else:\n            print(3)\n"
                ),
            ]
        )

    def test_nested_raising_paths(self):
        self.check_roundtrips(
            [
                (
                    "def f(x):\n    try:\n        try:\n      "
                    "      raise ValueError(x)\n"
                    "        finally:\n            print(1)\n"
                    "    finally:\n        print(2)\n"
                ),
                (
                    "def f(x):\n    try:\n        try:\n            try:\n"
                    "                raise ValueError(x) from None\n"
                    "            finally:\n                print(1)\n"
                    "        finally:\n            print(2)\n"
                    "    finally:\n        print(3)\n"
                ),
            ]
        )

    def test_metadata_and_single_return(self):
        source = (
            "def f(x):\n    try:\n        try:\n            return 1 / x\n"
            "        finally:\n            print(1)\n    finally:\n        print(2)\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertEqual(recovered.count("return "), 1)
        function = original.co_consts[0]
        changed = function.replace(co_exceptiontable=b"")
        tampered = original.replace(co_consts=(changed, *original.co_consts[1:]))
        self.assertFalse(verify(tampered, recovered))

    def test_unmodeled_inner_loop_cleanup_rejected(self):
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
