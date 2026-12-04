"""Check normalized decoding against the interpreter's authoritative dis output."""

import dis
import sys
import unittest

from pydecall.frontend.instructions import decode_native


@unittest.skipUnless(sys.version_info[:2] == (3, 12), "Native decoder verified on 3.12")
class InstructionTests(unittest.TestCase):
    def test_cache_spans_and_stack_effects(self):
        code = compile("a = 1\nb = a + 2\n", "fixture.py", "exec")
        result = decode_native(code)
        expected = list(dis.get_instructions(code))
        self.assertEqual(len(expected), len(result.instructions))
        self.assertEqual(sum(i.size for i in result.instructions), len(code.co_code))
        for actual, native in zip(result.instructions, expected, strict=True):
            self.assertEqual(
                (actual.offset, actual.opcode, actual.arg),
                (native.offset, native.opcode, native.arg),
            )
            args = [] if native.arg is None else [native.arg]
            self.assertEqual(
                actual.stack_fallthrough,
                dis.stack_effect(native.opcode, *args, jump=False),
            )
        binary = next(i for i in result.instructions if i.opname == "BINARY_OP")
        self.assertEqual(binary.cache_entries, 1)
        self.assertEqual(binary.size, 4)

    def test_jump_targets_are_byte_offsets(self):
        code = compile("for x in range(3):\n    y = x\n", "fixture.py", "exec")
        result = decode_native(code)
        expected = {
            i.offset: i.argval
            for i in dis.get_instructions(code)
            if i.opcode in dis.hasjabs or i.opcode in dis.hasjrel
        }
        actual = {
            i.offset: i.jump_target
            for i in result.instructions
            if i.jump_target is not None
        }
        self.assertEqual(actual, expected)
        for item in result.instructions:
            if item.jump_target is not None:
                self.assertEqual(
                    item.stack_taken, dis.stack_effect(item.opcode, item.arg, jump=True)
                )

    def test_exception_ranges_are_not_discarded(self):
        code = compile(
            "try:\n    x = 1 / 0\nexcept Exception:\n    x = 2\n", "fixture.py", "exec"
        )
        result = decode_native(code)
        self.assertEqual(
            result.exception_entries, tuple(dis.Bytecode(code).exception_entries)
        )
        self.assertTrue(result.exception_entries)


@unittest.skipUnless(
    sys.version_info[:2] in {(3, 13), (3, 14), (3, 15)},
    "Requires real Python 3.13 through 3.15",
)
class Instruction313Tests(unittest.TestCase):
    def test_cache_metadata_and_extended_arguments_match_dis(self):
        sources = [
            "def f(xs):\n    for x in xs:\n        print(x)\n",
            "\n".join(f"name_{index} = {index}" for index in range(300)),
        ]
        for source in sources:
            with self.subTest(source=source[:30]):
                module = compile(source, "fixture.py", "exec", dont_inherit=True)
                codes = [module] + [
                    item for item in module.co_consts if hasattr(item, "co_code")
                ]
                for code in codes:
                    result = decode_native(code)
                    oracle = list(dis.get_instructions(code, adaptive=False))
                    self.assertEqual(
                        sum(item.size for item in result.instructions),
                        len(code.co_code),
                    )
                    for actual, expected in zip(
                        result.instructions, oracle, strict=True
                    ):
                        self.assertEqual(
                            (actual.offset, actual.opcode, actual.arg),
                            (expected.offset, expected.opcode, expected.arg),
                        )
                        self.assertEqual(
                            actual.cache_entries,
                            sum(count for _, count, _ in (expected.cache_info or ())),
                        )
                        if expected.opcode in dis.hasjump:
                            self.assertEqual(actual.jump_target, expected.argval)
