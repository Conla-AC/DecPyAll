"""Render finite complex constants without introducing a shadowable constructor."""

import math
import struct

from pydecall.core.errors import DecompilationError


def _bits(value):
    return struct.pack(">dd", value.real, value.imag)


def complex_literal(value, constants=(), index=0):
    if not (math.isfinite(value.real) and math.isfinite(value.imag)):
        raise DecompilationError(
            "Nonfinite legacy complex literal origin is not implemented"
        )
    if index is None:
        origins = {
            complex_literal(value, constants, slot)
            for slot, item in enumerate(constants)
            if type(item) is complex and _bits(item) == _bits(value)
        }
        if len(origins) == 1:
            return origins.pop()
    # Old peephole optimizers kept both operands and the folded constant. Keep
    # the operand types and original stack peak when they prove this origin.
    if index is not None and index >= 2:
        origins = set()
        for left_slot, left in enumerate(constants[:index]):
            if type(left) not in {int, float}:
                continue
            for right in constants[left_slot + 1 : index]:
                if type(right) is not complex:
                    continue
                for operator, folded in (("+", left + right), ("-", left - right)):
                    if _bits(folded) == _bits(value):
                        origins.add(
                            "(" + repr(left) + operator + complex_literal(right) + ")"
                        )
        if len(origins) == 1:
            return origins.pop()
    if value.real == 0:
        imaginary = repr(abs(value.imag)) + "j"
        negative_real = math.copysign(1.0, value.real) < 0
        negative_imaginary = math.copysign(1.0, value.imag) < 0
        if value.imag == 0:
            if negative_real and negative_imaginary:
                return "-0.0j"
            if not negative_real and negative_imaginary:
                return "(-(1+0j)-(-1))"
            if negative_real:
                return "-(-(1+0j)-(-1))"
            return "0.0j"
        if negative_imaginary:
            return "-" + imaginary if negative_real else "(0-" + imaginary + ")"
        return "-(0-" + imaginary + ")" if negative_real else imaginary
    if value.imag == 0 and math.copysign(1.0, value.imag) < 0:
        return "-(" + repr(-value.real) + "+0.0j)"
    return repr(value)


class ComplexLiteral(complex):
    def __new__(cls, value, source):
        result = complex.__new__(cls, value)
        result.source = source
        return result

    def __init__(self, value, source):
        pass

    def __repr__(self):
        return self.source
