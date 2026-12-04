"""Patch identities must not be collapsed solely because magic numbers match."""

import unittest

from pydecall.validation.interpreters import InterpreterIdentity


class InterpreterIdentityTests(unittest.TestCase):
    def test_same_magic_does_not_collapse_patch_versions(self):
        first = InterpreterIdentity((3, 14, 0), "first", "aaaa0d0a", "python", "a")
        second = InterpreterIdentity((3, 14, 1), "second", "aaaa0d0a", "python", "b")
        self.assertNotEqual(first, second)
        self.assertEqual(first.as_dict()["release"], (3, 14, 0))
        self.assertEqual(second.as_dict()["release"], (3, 14, 1))

    def test_binary_identity_is_part_of_provenance(self):
        first = InterpreterIdentity((3, 12, 10), "build", "cb0d0d0a", "python", "a")
        second = InterpreterIdentity((3, 12, 10), "build", "cb0d0d0a", "python", "b")
        self.assertNotEqual(first, second)
