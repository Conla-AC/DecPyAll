"""Compile imports for proof; target modules are never imported."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class ImportTests(unittest.TestCase):
    def test_bindings_and_relative_levels(self):
        for source in [
            "import os\n",
            "import os.path as p\n",
            "from os import path as p, sep\n",
            "from . import x\n",
            "from ..package import item as alias\n",
            "def f():\n    import os\n    return os\n",
        ]:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertTrue(verify(original, translate(original)))

    def test_alias_and_level_mismatch_fail(self):
        source = "from ..package import item as alias\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, source.replace("..package", ".package")))
        self.assertFalse(verify(original, source.replace("as alias", "as other")))
