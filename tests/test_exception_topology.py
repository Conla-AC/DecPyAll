"""Typed handlers, finalizers and protected loop stacks are distinct graphs."""

import dis
import unittest

from pydecall.backends.exception_topology import classify_exception_topology
from pydecall.frontend.instructions import decode_native


class ExceptionTopologyTests(unittest.TestCase):
    def classify(self, source):
        code = compile(source, "fixture.py", "exec", dont_inherit=True).co_consts[0]
        decoded = decode_native(code)
        return classify_exception_topology(
            decoded.instructions, decoded.exception_entries
        )

    def test_multiple_typed_handlers_not_finalizer(self):
        topology = self.classify(
            "def f(x):\n    try:\n        y = 1 / x\n"
            "    except ValueError:\n        y = 1\n"
            "    try:\n        y += 1\n    except TypeError:\n        y = 2\n"
            "    return y\n"
        )
        self.assertEqual(len(topology.typed_targets), 2)
        self.assertEqual(topology.unwind_targets, ())

    def test_real_finalizer(self):
        topology = self.classify(
            "def f(x):\n    try:\n        y = 1 / x\n"
            "    except ValueError:\n        y = 1\n"
            "    finally:\n        print(x)\n    return y\n"
        )
        self.assertEqual(len(topology.typed_targets), 1)
        self.assertEqual(len(topology.unwind_targets), 1)

    def test_loop_protected_depth_matches_target_exception_table(self):
        source = (
            "def f(xs):\n    for x in xs:\n        try:\n            print(x)\n"
            "        except ValueError:\n            pass\n"
        )
        topology = self.classify(source)
        code = compile(source, "fixture.py", "exec", dont_inherit=True).co_consts[0]
        expected = tuple(
            sorted(
                {e.depth for e in dis.Bytecode(code).exception_entries if not e.lasti}
            )
        )
        self.assertEqual(topology.protected_depths, expected)
