"""Match the recorded exact-patch catalog against its own interpreter."""

import dis
import hashlib
import importlib.util
import json
import sys
import unittest
from pathlib import Path


class RuntimeOpcodeTests(unittest.TestCase):
    def test_exact_patch_opcode_ids(self):
        release = ".".join(map(str, sys.version_info[:3]))
        path = Path(__file__).resolve().parent.parent / "data/opcodes/releases"
        fixture = path / (release + ".json")
        if not fixture.exists():
            self.skipTest("No recorded opcode fixture for this exact patch release")
        catalog = json.loads(fixture.read_text(encoding="utf-8"))
        with Path(sys.executable).open("rb") as stream:
            binary_hash = hashlib.file_digest(stream, "sha256").hexdigest()
        if binary_hash != catalog["executable_sha256"]:
            self.skipTest("No opcode fixture for this exact interpreter binary/build")
        self.assertEqual(catalog["release"], list(sys.version_info[:3]))
        self.assertEqual(catalog["magic_hex"], importlib.util.MAGIC_NUMBER.hex())
        observed = {item["name"]: item["number"] for item in catalog["opcodes"]}
        self.assertEqual(observed, dict(dis.opmap))
        table = dis._inline_cache_entries
        for item in catalog["opcodes"]:
            expected = (
                table.get(item["name"], 0)
                if isinstance(table, dict)
                else table[item["number"]]
                if item["number"] < len(table)
                else None
            )
            self.assertEqual(item["cache_entries"], expected)
