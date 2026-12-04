"""Expression, annotation and superclass recovery with exact recompilation."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class LanguageExpansionTests(unittest.TestCase):
    def check_samples(self, samples):
        for source in samples:
            with self.subTest(source=source):
                code = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(code)
                self.assertTrue(verify(code, recovered), recovered)

    def test_dynamic_mapping_keys_preserve_evaluation_order(self):
        self.check_samples(
            [
                "def f(k, v):\n    return {k:v, 42:'answer', None:...}\n",
                "def f():\n    return {key():value(), key():next_value()}\n",
                "def f(a,b,c):\n    return {1:a, 2:b, (3,4):c}\n",
                "def f(x):\n    return {**{'a': x}, 1:more()}\n",
            ]
        )

    def test_sets_and_ellipsis(self):
        self.check_samples(
            [
                "x = {1, 2, 3}\ny = ...\n",
                "def f(x):\n    return x in {'a', 'b', 'c'}\n",
                "def f(x):\n    return {first(), *x, last()}\n",
                "def f(x):\n    return {x, 2}\n",
            ]
        )

    def test_lambda_defaults_closures_and_expression_arguments(self):
        self.check_samples(
            [
                "f = lambda x=1, *, y=2: x+y\n",
                "def f(x):\n    return lambda y: x+y\n",
                "answer = sorted(items, key=lambda x: x[1])\n",
                "def f(factory):\n    fn = lambda x=factory(): x\n    return fn\n",
            ]
        )

    def test_annotations_do_not_change_definition_time_effects(self):
        self.check_samples(
            [
                "def f(x:int=1, /, y:str='a', *args:tuple, "
                "z:bytes=b'a', **kw:dict)->bool:\n    return x\n",
                "def f(x: annotation() = default()) -> result_type():\n    return x\n",
                "from __future__ import annotations\n"
                "def f(x: list[str], y: 'Other')->int:\n    return y\n",
            ]
        )

    def test_superclass_cells_and_explicit_super_arguments(self):
        self.check_samples(
            [
                "class C(B):\n    def f(self):\n        return super().f()\n",
                "class C(B):\n    def f(self,x):\n        return super(C,self).f(x)\n",
                "class C(B):\n    def f(self):\n        return super().value\n",
                "class C(B):\n    def f(self):\n        self.x=1\n"
                "        return super().f()\n",
            ]
        )
