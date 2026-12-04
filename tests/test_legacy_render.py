"""Actual 2.7 literal recovery, immutability and dependency-global invariants."""

import hashlib
import importlib.util
import io
import os
import tempfile
import unittest
from pathlib import Path

from pydecall.application.pipeline import decompile
from pydecall.backends.legacy import _signature
from pydecall.backends.legacy_render import render_legacy_source
from pydecall.validation.legacy_compiler import compile_legacy_source


@unittest.skipUnless(
    os.environ.get("PYDECALL_PYTHON_2_7") and importlib.util.find_spec("uncompyle6"),
    "Requires explicit Python 2.7 interpreter and pinned legacy dependencies",
)
class LegacyRenderTests(unittest.TestCase):
    def check_roundtrips(self, samples):
        from uncompyle6.semantics.pysource import SourceWalker
        from xdis.cross_types import UnicodeForPython3
        from xdis.load import load_module_from_file_object

        interpreter = os.environ["PYDECALL_PYTHON_2_7"]
        unchanged_repr = UnicodeForPython3.__repr__
        unchanged_walker = SourceWalker.n_LOAD_CONST
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.pyc"
            for source in samples:
                with self.subTest(source=source):
                    payload = compile_legacy_source(interpreter, (2, 7), source)
                    path.write_bytes(payload)
                    before_hash = hashlib.sha256(payload).hexdigest()
                    original = load_module_from_file_object(io.BytesIO(payload))[3]
                    before_signature = _signature(original)
                    rendered = render_legacy_source(original, (2, 7))
                    self.assertEqual(_signature(original), before_signature)
                    result = decompile(path)
                    self.assertTrue(result.verified)
                    rebuilt = compile_legacy_source(interpreter, (2, 7), result.source)
                    rebuilt_code = load_module_from_file_object(io.BytesIO(rebuilt))[3]
                    self.assertEqual(_signature(rebuilt_code), before_signature)
                    self.assertEqual(
                        hashlib.sha256(path.read_bytes()).hexdigest(), before_hash
                    )
                    self.assertIs(UnicodeForPython3.__repr__, unchanged_repr)
                    self.assertIs(SourceWalker.n_LOAD_CONST, unchanged_walker)
                    self.assertTrue(rendered.strip())

    def test_unicode_literals_and_escapes(self):
        self.check_roundtrips(
            [
                "text = u'\\u4e2d\\u6587'\n",
                'text = u"can\'t\\n\\u4e2d"\n',
                "def f():\n    return u'\\U0001f600'\n",
                "text = u'\\x00\\t\\\\\\\"'\n",
                "text = u'\\ud800'\n",
                "def f(value=u'\\u4e2d', mapping={u'\\u6587': b'\\xff'}):\n"
                "    return value\n",
            ]
        )

    def test_byte_literals_and_valid_utf8_bytes(self):
        self.check_roundtrips(
            [
                "raw = '\\xff\\x00'\n",
                "raw = '\\xc3\\xa9'\n",
                "raw = b'abc'\ntext = u'abc'\nnumber = 42L\n",
            ]
        )

    def test_docstring_types_in_nested_scopes(self):
        self.check_roundtrips(
            [
                "u'\\u4e2d\\u6587'\nvalue = 1\n",
                "def f():\n    u'\\u4e2d\\u6587'\n    return u'abc'\n",
                "def f():\n    '\\xff\\x00'\n    return 1\n",
                "def f():\n    u''\n    return 1\n",
                "class C:\n    u'\\u4e2d'\n    def f(self):\n"
                "        u'\\u6587'\n        return 1\n",
                (
                    "def outer():\n    u'outer'\n    def inner():\n"
                    "        u'\\u4e2d'\n        return 1\n    return inner\n"
                ),
            ]
        )

    def test_future_unicode_flag_keeps_bytes_distinct(self):
        self.check_roundtrips(
            [
                "from __future__ import unicode_literals\n"
                "raw = b'abc'\ntext = u'\\u4e2d'\n",
                (
                    "from __future__ import unicode_literals\n"
                    "def f():\n    b'bytes doc'\n    return b'bytes value'\n"
                ),
                (
                    "b'doc'\nfrom __future__ import unicode_literals\n"
                    "text = u'\\u4e2d'\n"
                ),
            ]
        )

    def test_unicode_line_separator_does_not_shift_token_rows(self):
        self.check_roundtrips(
            [
                "def f():\n    u'first\\u2028second'\n    return u'\\u4e2d'\n",
            ]
        )
