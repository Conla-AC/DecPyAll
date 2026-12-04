"""Private binding mangling is allowed only under the owning class context."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify

SOURCE = "class C:\n    def __method(self):\n        return self.__value\n"


class PrivateMethodTests(unittest.TestCase):
    def test_private_and_dunder(self):
        for source in [
            SOURCE,
            SOURCE.replace("class C", "class _C"),
            SOURCE.replace("__method", "__method__"),
        ]:
            original = compile(source, "fixture.py", "exec", dont_inherit=True)
            self.assertTrue(verify(original, translate(original)))

    def test_conditional_private_definition(self):
        source = (
            "class C:\n    if enabled:\n        def __method(self):\n"
            "            return 1\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_property_setter(self):
        source = (
            "class C:\n    @property\n    def value(self):\n"
            "        return self.__value\n"
            "    @value.setter\n    def value(self, v):\n        self.__value = v\n"
        )
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
