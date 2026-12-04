"""Version-keyed opcode metadata, separate from decompiler capabilities."""

from .registry import TARGET_VERSIONS, inventory

__all__ = ["TARGET_VERSIONS", "inventory"]
