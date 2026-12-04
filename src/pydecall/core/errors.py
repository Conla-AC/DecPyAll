"""Public, actionable failures."""


class DecompilationError(Exception):
    """Input cannot be faithfully decompiled by an available backend."""


class UnbalancedStackError(DecompilationError):
    """A candidate statement region leaves an expression value on the stack."""
