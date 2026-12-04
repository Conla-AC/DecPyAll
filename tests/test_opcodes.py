"""Opcode version scope and metadata checks."""

import importlib.util
import unittest

from pydecall.frontend.opcodes import TARGET_VERSIONS, inventory


class ScopeTests(unittest.TestCase):
    def test_python12_uses_actual_version_definitions(self):
        from pydecall.frontend.opcodes.historical import python12_table

        record = python12_table()
        opmap = {entry["name"]: entry["number"] for entry in record["opcodes"]}
        self.assertEqual(opmap["LOAD_CONST"], 100)
        self.assertEqual(opmap["UNARY_CALL"], 14)
        self.assertEqual(opmap["LOAD_LOCAL"], 115)
        self.assertEqual(opmap["SET_LINENO"], 127)
        self.assertNotIn("EXTENDED_ARG", opmap)
        self.assertEqual(len(opmap), len(set(opmap.values())))

    def test_target_scope_is_explicit(self):
        self.assertEqual(len(TARGET_VERSIONS), 31)
        for version in [(1, 0), (1, 6), (2, 0), (2, 7), (3, 0), (3, 15)]:
            self.assertIn(version, TARGET_VERSIONS)

    @unittest.skipUnless(importlib.util.find_spec("xdis"), "requires legacy extra")
    def test_enumeration_and_missing_versions_are_distinct(self):
        records = inventory()
        self.assertEqual(len(records), 31)
        py20 = next(r for r in records if r["python"] == "2.0")
        self.assertTrue(any(op["name"] == "LOAD_CONST" for op in py20["opcodes"]))
        self.assertTrue(all(not r["decompilation_verified"] for r in records))
        self.assertTrue(
            all(r["status"] == "missing" for r in records if not r["opcodes"])
        )

    @unittest.skipUnless(importlib.util.find_spec("xdis"), "requires legacy extra")
    def test_inventory_mutation_does_not_corrupt_cache(self):
        first = inventory()
        first[0]["opcodes"].clear()
        self.assertNotEqual(first, inventory())
