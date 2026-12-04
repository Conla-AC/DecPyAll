"""Nested handlers preserve a proven outer active exception, not an iterator slot."""

import unittest

from pydecall.backends.native import translate
from pydecall.backends.nested_handlers import project_active_handler_leaf
from pydecall.frontend.instructions import decode_native
from pydecall.validation.recompile import verify

SOURCE = (
    "def f(x):\n    try:\n        one(x)\n    except:\n        cleanup()\n"
    "        try:\n            two(x)\n        except ValueError:\n            pass\n"
    "        raise\n"
)


class NestedActiveHandlerTests(unittest.TestCase):
    def test_missing_owner_never_renders(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True).co_consts[0]
        decoded = decode_native(original)
        entries = tuple(e for e in decoded.exception_entries if e.lasti or e.depth != 0)

        def forbidden(*args, **kwargs):
            self.fail("Unowned exception region reached the source renderer")

        self.assertIsNone(
            project_active_handler_leaf(decoded.instructions, entries, forbidden)
        )

    def test_wrong_owner_depth_never_renders(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True).co_consts[0]
        decoded = decode_native(original)
        entries = tuple(
            e._replace(depth=4) if not e.lasti and e.depth == 0 else e
            for e in decoded.exception_entries
        )

        def forbidden(*args, **kwargs):
            self.fail("Wrong-depth owner reached the source renderer")

        self.assertIsNone(
            project_active_handler_leaf(decoded.instructions, entries, forbidden)
        )

    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)

    def test_duplicated_reraise(self):
        self.check_source(SOURCE)

    def test_shared_continuation(self):
        self.check_source(
            SOURCE.replace(
                "        raise\n",
                "        if x:\n            after(x)\n        raise\n",
            )
        )

    def test_inner_alias_and_typed_owner(self):
        source = SOURCE.replace("    except:\n", "    except RuntimeError:\n")
        source = source.replace(
            "except ValueError:", "except ValueError as err:"
        ).replace("            pass", "            print(err)")
        self.check_source(source)
