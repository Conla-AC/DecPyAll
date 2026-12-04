"""Adversarial checks against false-positive recompilation verification."""

import struct
import unittest

from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import constant_key, fingerprint, verify


class PrecisionTests(unittest.TestCase):
    def test_changed_code_identity_is_rejected(self):
        code = compile("value = 42", "fixture.py", "exec")
        self.assertFalse(verify(code.replace(co_name="wrong_name"), "value = 42"))
        self.assertFalse(verify(code.replace(co_qualname="wrong"), "value = 42"))

    def test_nested_code_identity_is_checked(self):
        code = compile("def f():\n    return 1\n", "fixture.py", "exec")
        constants = tuple(
            value.replace(co_name="wrong") if hasattr(value, "co_code") else value
            for value in code.co_consts
        )
        self.assertNotEqual(
            fingerprint(code), fingerprint(code.replace(co_consts=constants))
        )

    def test_nan_payload_bits_are_not_lost(self):
        first = struct.unpack(">d", bytes.fromhex("7ff8000000000001"))[0]
        second = struct.unpack(">d", bytes.fromhex("7ff8000000000002"))[0]
        self.assertEqual(repr(first), repr(second))
        self.assertNotEqual(constant_key(first), constant_key(second))
        self.assertNotEqual(constant_key((first,)), constant_key((second,)))

    def test_signed_zero_and_bool_identity(self):
        self.assertNotEqual(constant_key(0.0), constant_key(-0.0))
        self.assertNotEqual(constant_key(True), constant_key(1))

    def test_frozenset_order_does_not_matter(self):
        self.assertEqual(
            constant_key(frozenset([1, 2])), constant_key(frozenset([2, 1]))
        )

    def test_unknown_constants_fail_closed(self):
        with self.assertRaises(DecompilationError):
            constant_key(object())

    def test_locations_are_explicitly_not_in_executable_fingerprint(self):
        first = compile("value = 42", "one.py", "exec")
        second = compile("\n\nvalue = 42", "two.py", "exec")
        self.assertEqual(fingerprint(first), fingerprint(second))
