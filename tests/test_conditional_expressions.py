"""Conditional operand joins must retain prefix stacks and exact recompilation."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify

SOURCE = "def f(a,b,c):\n    return sink(b if a else c, a,b,c)\n"


class ConditionalExpressionTests(unittest.TestCase):
    def test_mutated_tail_call_is_not_merged(self):
        original = compile(
            "def f(a,b,c):\n    return sink(b if a else c)\n", "fixture.py", "exec"
        )
        child = original.co_consts[0]
        calls = [i for i in dis.get_instructions(child) if i.opname == "CALL"]
        self.assertEqual(len(calls), 2)
        code = bytearray(child.co_code)
        code[calls[-1].offset + 1] = 0
        constants = (child.replace(co_code=bytes(code)),) + original.co_consts[1:]
        mutated = original.replace(co_consts=constants)
        try:
            recovered = translate(mutated)
        except DecompilationError:
            return
        self.assertTrue(verify(mutated, recovered))
        self.assertFalse(verify(original, recovered))

    def test_nested_operand_graphs(self):
        for expression in ["(b if a else c) or a", "b if a else (c or b)"]:
            source = "def f(a,b,c):\n    return sink(" + expression + ", a,b,c)\n"
            with self.subTest(expression=expression):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertTrue(verify(original, translate(original)))

    def test_duplicated_tail_call(self):
        original = compile(
            "def f(a,b,c):\n    return sink(b if a else c)\n", "fixture.py", "exec"
        )
        recovered = translate(original)
        self.assertTrue(verify(original, recovered), recovered)
        self.assertEqual(recovered.count("sink("), 1)

    def test_expression_contexts(self):
        for source in [
            SOURCE,
            "def f(a,b,c):\n    return (1, b if a else c, a,b,c)\n",
            "def f(a,b,c):\n    return sink(b if a is None else c, a,b,c)\n",
            "def f(a,b,c):\n    return sink(left() if a else right(), a,b,c)\n",
        ]:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)
                self.assertIn(" if ", recovered)
