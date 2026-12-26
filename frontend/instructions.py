"""Normalize instruction sizes, byte-offset jump targets and stack effects."""

from __future__ import annotations

import dis
import importlib.util
import sys
import types
from pathlib import Path

from pydecall.core.errors import DecompilationError
from pydecall.core.instructions import DecodedCode, Instruction
from pydecall.frontend.pyc import MAX_INPUT_BYTES, load_pyc


def _native_effect(opcode: int, arg: int | None, jump: bool) -> int:
    if arg is None:
        return dis.stack_effect(opcode, jump=jump)
    return dis.stack_effect(opcode, arg, jump=jump)


def decode_native(code: types.CodeType) -> DecodedCode:
    """Decode the running CPython version, including real inline-cache spans."""
    version = sys.version_info[:2]
    if version not in {
        (3, 8),
        (3, 9),
        (3, 10),
        (3, 11),
        (3, 12),
        (3, 13),
        (3, 14),
        (3, 15),
    }:
        raise DecompilationError(
            "Native normalized decoder currently requires Python 3.8 through 3.15"
        )
    if len(code.co_code) % 2:
        raise DecompilationError("Truncated wordcode")
    try:
        raw = list(
            dis.get_instructions(code, show_caches=True, adaptive=False)
            if version >= (3, 11)
            else dis.get_instructions(code)
        )
        records = []
        index = 0
        while index < len(raw):
            item = raw[index]
            if item.opname == "CACHE" or item.opname.startswith("<"):
                raise DecompilationError(f"Invalid opcode at offset {item.offset}")
            following = index + 1
            while following < len(raw) and raw[following].opname == "CACHE":
                following += 1
            end = raw[following].offset if following < len(raw) else len(code.co_code)
            jump = item.opcode in getattr(dis, "hasjump", dis.hasjabs + dis.hasjrel)
            caches = following - index - 1
            if version >= (3, 13):
                caches = sum(count for _, count, _ in (item.cache_info or ()))
            opname = item.opname.replace("POP_JUMP_FORWARD_", "POP_JUMP_").replace(
                "POP_JUMP_BACKWARD_", "POP_JUMP_"
            )
            argument_repr = item.argrepr
            argument = item.arg
            argument_value = (
                code.co_consts[item.arg] if item.opname == "KW_NAMES" else item.argval
            )
            if version < (3, 11):
                operators = {
                    "POWER": "**",
                    "MULTIPLY": "*",
                    "MATRIX_MULTIPLY": "@",
                    "FLOOR_DIVIDE": "//",
                    "TRUE_DIVIDE": "/",
                    "MODULO": "%",
                    "ADD": "+",
                    "SUBTRACT": "-",
                    "LSHIFT": "<<",
                    "RSHIFT": ">>",
                    "AND": "&",
                    "XOR": "^",
                    "OR": "|",
                }
                prefix, _, operation = opname.partition("_")
                if prefix in {"BINARY", "INPLACE"} and operation in operators:
                    argument_repr = operators[operation] + (
                        "=" if prefix == "INPLACE" else ""
                    )
                    opname = "BINARY_OP"
                elif opname == "JUMP_ABSOLUTE":
                    opname = (
                        "JUMP_BACKWARD"
                        if item.argval <= item.offset
                        else "JUMP_FORWARD"
                    )
                elif opname == "DUP_TOP":
                    opname, argument, argument_value = "COPY", 1, 1
            records.append(
                Instruction(
                    item.offset,
                    end - item.offset,
                    item.opcode,
                    opname,
                    argument,
                    argument_value,
                    argument_repr,
                    item.argval if jump else None,
                    caches,
                    _native_effect(item.opcode, item.arg, False),
                    _native_effect(item.opcode, item.arg, True) if jump else None,
                    getattr(item.positions, "lineno", None)
                    if version >= (3, 13)
                    else None,
                )
            )
            index = following
        offsets = {item.offset for item in records}
        if any(
            item.jump_target not in offsets
            for item in records
            if item.jump_target is not None
        ):
            raise DecompilationError("Jump target does not address an instruction")
        return DecodedCode(
            version,
            tuple(records),
            len(code.co_code),
            tuple(getattr(dis.Bytecode(code), "exception_entries", ())),
            "stdlib dis",
        )
    except (IndexError, ValueError, TypeError) as exc:
        raise DecompilationError("Malformed native bytecode") from exc


def decode_pyc(path: Path) -> DecodedCode:
    """Decode native 3.12 or pre-cache foreign CPython; never guess cache layouts."""
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise DecompilationError("PYC exceeds 32 MiB limit")
    with path.open("rb") as stream:
        if stream.read(4) == importlib.util.MAGIC_NUMBER:
            return decode_native(load_pyc(path))
    try:
        import xdis
        from xdis import Bytecode
        from xdis.cross_dis import xstack_effect
        from xdis.load import load_module
        from xdis.op_imports import get_opcode_module
    except ImportError as exc:
        raise DecompilationError("Foreign instruction decoding requires xdis") from exc
    try:
        info = load_module(str(path))
        version, code = info[0][:2], info[3]
        if info[4]:
            raise DecompilationError("Only CPython instruction decoding is implemented")
        if version >= (3, 11):
            raise DecompilationError(
                "Foreign inline-cache decoding is not yet verified"
            )
        if hasattr(xdis.version_info, "PythonImplementation"):
            opc = get_opcode_module(
                version, xdis.version_info.PythonImplementation.CPython
            )
        else:
            opc = get_opcode_module(version)
        raw = list(Bytecode(code, opc))
        records = []
        for index, item in enumerate(raw):
            if not 0 <= item.opcode < 256 or item.opname.startswith("<"):
                raise DecompilationError("Invalid serialized opcode")
            end = raw[index + 1].offset if index + 1 < len(raw) else len(code.co_code)
            jump = item.opcode in opc.hasjabs or item.opcode in opc.hasjrel
            # Provider sentinel values represent unknown, not real, stack effects.
            fall = xstack_effect(item.opcode, opc, item.arg or 0, jump=False)
            taken = (
                xstack_effect(item.opcode, opc, item.arg or 0, jump=True)
                if jump
                else None
            )
            records.append(
                Instruction(
                    item.offset,
                    end - item.offset,
                    item.opcode,
                    item.opname,
                    item.arg,
                    item.argval,
                    item.argrepr,
                    item.argval if jump else None,
                    0,
                    fall if fall is not None and fall > -9 else None,
                    taken if taken is not None and taken > -9 else None,
                )
            )
        offsets = {item.offset for item in records}
        if any(
            item.jump_target not in offsets
            for item in records
            if item.jump_target is not None
        ):
            raise DecompilationError(
                "Foreign jump target is not an instruction boundary"
            )
        if sum(item.size for item in records) != len(code.co_code):
            raise DecompilationError(
                "Foreign decoder did not consume complete bytecode"
            )
        return DecodedCode(
            version, tuple(records), len(code.co_code), (), f"xdis {xdis.__version__}"
        )
    except DecompilationError:
        raise
    except Exception as exc:
        raise DecompilationError(f"Foreign instruction decoding failed: {exc}") from exc
