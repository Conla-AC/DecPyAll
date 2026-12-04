"""Layout proposals preserve literal bytes and stay bounded."""

import unittest

from pydecall.backends.legacy_layout import flatten_else_candidates


class LegacyLayoutTests(unittest.TestCase):
    def test_simple_and_limit(self):
        source = "if x:\n    return 1L\nelse:\n    return 2L\n"
        self.assertEqual(
            list(flatten_else_candidates(source)), ["if x:\n    return 1L\nreturn 2L\n"]
        )
        self.assertEqual(list(flatten_else_candidates(source, 0)), [])

    def test_multiline_string_not_dedented(self):
        source = "if x:\n    return 1\nelse:\n    text = u'''a\n    else:\n    b'''\n"
        candidate = next(flatten_else_candidates(source))
        self.assertIn("u'''a\n    else:\n    b'''", candidate)
        self.assertIn("\ntext = ", candidate)

    def test_inline_else_not_rewritten(self):
        self.assertEqual(list(flatten_else_candidates("x = a if b else c\n")), [])
