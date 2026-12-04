"""Short-circuit operands remain expressions, not duplicated evaluations."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify


class ShortCircuitTests(unittest.TestCase):
    def check_source(self, source):
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        return recovered

    def test_boolean_expression_trees(self):
        for expression in [
            "a and b",
            "a or b",
            "a and b and c",
            "(a and b) or c",
            "a and (b or c)",
        ]:
            with self.subTest(expression=expression):
                self.check_source("def f(a,b,c):\n    return " + expression + "\n")

    def test_assignment_and_argument_stack(self):
        self.check_source("def f(a,b):\n    x = a and b\n    return x\n")
        self.check_source("def f(a,b):\n    return sink(a and b)\n")
        self.check_source("def f(a,b):\n    return (1, a or b)\n")

    def test_calls_and_finalizer(self):
        recovered = self.check_source(
            "def f():\n    try:\n        return left() and right()\n"
            "    finally:\n        cleanup()\n"
        )
        self.assertEqual(recovered.count("left()"), 1)
        self.assertEqual(recovered.count("right()"), 1)

    def test_wrong_copy_depth_rejected(self):
        original = compile("def f(a,b):\n    return a and b\n", "fixture.py", "exec")
        child = original.co_consts[0]
        copy = next(i for i in dis.get_instructions(child) if i.opname == "COPY")
        code = bytearray(child.co_code)
        code[copy.offset + 1] = 2
        constants = (child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        with self.assertRaises(DecompilationError):
            translate(original.replace(co_consts=constants))
