"""Compiler-unprotected coroutine jumps require in-frame stack-consistent targets."""

import dis
import unittest

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verify

SOURCE = "async def f(x):\n    while ready():\n        await x\n    return x\n"


class CoroutineJumpGapTests(unittest.TestCase):
    def test_while_await(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_iterator_prefix_await(self):
        source = "async def f(xs):\n    for x in xs:\n        await x\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))

    def test_jump_into_frame_prologue_rejected(self):
        original = compile(SOURCE, "fixture.py", "exec", dont_inherit=True)
        child = original.co_consts[0]
        jump = next(
            i for i in dis.get_instructions(child) if i.opname == "JUMP_BACKWARD"
        )
        code = bytearray(child.co_code)
        code[jump.offset + 1] = jump.arg + jump.argval // 2
        mutated = child.replace(co_code=bytes(code))
        changed = original.replace(co_consts=(mutated,) + original.co_consts[1:])
        with self.assertRaises(DecompilationError):
            translate(changed)
