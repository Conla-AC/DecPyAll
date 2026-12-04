"""Correct the CPython 2.0 code layout without changing xdis globals."""

import io
import struct
from functools import lru_cache

from pydecall.core.errors import DecompilationError


@lru_cache(maxsize=1)
def _python20_reader():
    from xdis.codetype.code15 import Code15
    from xdis.unmarshal import _VersionIndependentUnmarshaller

    class Python20Reader(_VersionIndependentUnmarshaller):
        def t_code(self, save_ref, bytes_for_s=False):
            # Official v2.0 marshal.c: four shorts, then code, consts, names,
            # varnames, filename, name, firstlineno, lnotab. Closure fields
            # first appear in 2.1; xdis 6.1.8 incorrectly reads them in 2.0.
            if save_ref:
                raise DecompilationError(
                    "Reference flags are invalid in Python 2.0 marshal"
                )
            argcount, nlocals, stacksize, flags = struct.unpack("<4h", self.fp.read(8))
            code = self.r_object(bytes_for_s=True)
            consts, names, varnames, filename, name = (
                self.r_object() for _ in range(5)
            )
            firstlineno = struct.unpack("<h", self.fp.read(2))[0]
            lnotab = self.r_object(bytes_for_s=True)
            result = Code15(
                argcount,
                nlocals,
                stacksize,
                flags,
                code,
                consts,
                names,
                varnames,
                filename,
                name,
                firstlineno,
                lnotab,
            )
            result.co_cellvars = result.co_freevars = ()
            return result

    return Python20Reader


def load_legacy_bytes(data):
    from pydecall.frontend.headers import inspect_header

    inspect_header(data)
    if data[:4] != b"\x87\xc6\r\n":
        from xdis.load import load_module_from_file_object

        return load_module_from_file_object(io.BytesIO(data))
    stream = io.BytesIO(data[8:])
    reader = _python20_reader()(stream, 50823, False, code_objects={})
    code = reader.load()
    if stream.read(1) or not hasattr(code, "co_code"):
        raise DecompilationError("Invalid Python 2.0 code payload")
    return (
        (2, 0),
        struct.unpack_from("<I", data, 4)[0],
        50823,
        code,
        False,
        None,
        None,
    )
