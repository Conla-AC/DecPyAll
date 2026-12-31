"""Version-independent instruction records; unknown metadata stays unknown."""

from __future__ import annotations

from pydecall.core.compat import dataclass


@dataclass(frozen=True, slots=True)
class Instruction:
    offset: int
    size: int
    opcode: int
    opname: str
    arg: int | None
    argval: object
    argrepr: str
    jump_target: int | None
    cache_entries: int | None
    stack_fallthrough: int | None
    stack_taken: int | None
    source_line: int | None = None


@dataclass(frozen=True, slots=True)
class DecodedCode:
    version: tuple[int, int]
    instructions: tuple[Instruction, ...]
    bytecode_size: int
    exception_entries: tuple
    provider: str
