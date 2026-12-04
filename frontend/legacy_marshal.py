"""Read historical code layouts without changing xdis globals."""

import io
import struct
from functools import lru_cache

from pydecall.core.errors import DecompilationError
from pydecall.core.legacy_dependencies import ensure_legacy_dependencies


@lru_cache(maxsize=1)
def _early_reader():
    from xdis.codetype.code13 import Code13
    from xdis.magics import magic_int2tuple
    from xdis.unmarshal import _VersionIndependentUnmarshaller

    class EarlyReader(_VersionIndependentUnmarshaller):
        def t_code(self, save_ref, bytes_for_s=False):
            if save_ref:
                raise DecompilationError("Reference flags are invalid in early marshal")
            self.version_tuple = magic_int2tuple(self.magic_int)
            # 1.0-1.2 marshal.c writes five objects, with no argument/local
            # counts. In 1.0/1.1 a lambda's code name is actually None.
            code = self.r_object(bytes_for_s=True)
            consts, names, filename, name = (self.r_object() for _ in range(4))
            result = Code13(
                0,
                0,
                0,
                code,
                consts,
                names,
                (),
                filename,
                "<anonymous>" if name is None else name,
            )
            result.co_name = name
            return result

    return EarlyReader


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

    header = inspect_header(data)
    ensure_legacy_dependencies()
    early = all(version < (1, 3) for version in header.versions)
    if not early and data[:4] != b"\x87\xc6\r\n":
        from xdis.load import load_module_from_file_object

        return load_module_from_file_object(io.BytesIO(data))
    stream = io.BytesIO(data[8:])
    magic = struct.unpack_from("<H", data)[0]
    reader_type = _early_reader() if early else _python20_reader()
    reader = reader_type(stream, magic, False, code_objects={})
    code = reader.load()
    if stream.read(1) or not hasattr(code, "co_code"):
        raise DecompilationError("Invalid historical code payload")
    return (
        reader.version_tuple if early else (2, 0),
        struct.unpack_from("<I", data, 4)[0],
        magic,
        code,
        False,
        None,
        None,
    )
