"""Compile-only legacy scripts without assuming modern syntax or stdlib APIs.

Source-level 2.0 compatibility is not a claim of runtime verification for 2.0.
Only releases exercised by real fixture interpreters count as verified support.
"""

import base64
import binascii
import os
import subprocess

from pydecall.core.errors import DecompilationError
from pydecall.frontend.pyc import MAX_INPUT_BYTES


def compiler_script(version: tuple[int, int]) -> str:
    if (
        len(version) != 2
        or any(type(part) is not int for part in version)
        or not (
            version[0] == 1
            and 0 <= version[1] <= 6
            or version[0] == 2
            and 0 <= version[1] <= 7
            or version[0] == 3
            and 0 <= version[1] <= 8
        )
    ):
        raise DecompilationError("No legacy compiler protocol for this version")
    if version[0] == 1:
        # 1.0 has no imp.get_magic or base64 module. Only sys and marshal are
        # required; a version check prevents labelling a different compiler 1.x.
        magic = {
            0: b"\x02\x99\x99\x00",
            1: b"\x03\x99\x99\x00",
            2: b"\x03\x99\x99\x00",
            3: b"\x89.\r\n",
            4: b"\x04\x17\r\n",
            5: b"\x99N\r\n",
            6: b"\xfc\xc4\r\n",
        }[version[1]]
        literal = repr(magic)[1:]
        release = f"1.{version[1]}"
        emit = (
            "for c in data:\n    print '%02x' % ord(c),\n"
            if version == (1, 1)
            else "for c in data:\n    sys.stdout.write('%02x' % ord(c))\n"
        )
        return (
            "import marshal,sys\n"
            f"if sys.version[:3] != '{release}': sys.exit(2)\n"
            "code=compile(sys.stdin.read(),'<recovered>','exec')\n"
            f"data={literal}+'\\0\\0\\0\\0'+marshal.dumps(code)\n" + emit
        )
    padding = 4 if version < (3, 3) else 8 if version < (3, 7) else 12
    if version in {(2, 0), (2, 1)}:
        # A trusted core build can compile PYC without installed optional stdlib
        # modules. Bound the temporary formatting list rather than allocating a
        # string object for every byte of a large marshal payload at once.
        return (
            "import imp,marshal,sys\n"
            "code=compile(sys.stdin.read(),'<recovered>','exec')\n"
            f"data=imp.get_magic()+chr(0)*{padding}+marshal.dumps(code)\n"
            "for start in range(0,len(data),4096):\n"
            "    block=data[start:start+4096]\n"
            "    sys.stdout.write(''.join(['%02x' % ord(c) for c in block]))\n"
        )
    if version[0] == 2:
        # Python 2.0 has compile(source, filename, mode), no b64encode and no
        # bytes-literal prefix. The worker itself has no inherited future flags.
        return (
            "import base64,imp,marshal,string,sys; "
            "source=sys.stdin.read(); "
            "code=compile(source,'<recovered>','exec'); "
            f"data=imp.get_magic()+chr(0)*{padding}+marshal.dumps(code); "
            "sys.stdout.write(string.join(string.split(base64.encodestring(data)),''))"
        )
    return (
        "import base64,imp,marshal,sys; "
        "source=sys.stdin.buffer.read().decode('utf-8'); "
        "code=compile(source,'<recovered>','exec'); "
        f"data=imp.get_magic()+b'\\0'*{padding}+marshal.dumps(code); "
        "sys.stdout.write(base64.b64encode(data).decode('ascii'))"
    )


def compiler_arguments(interpreter: str, version: tuple[int, int]) -> list[str]:
    command = compiler_script(version)
    # -E is present in 2.2, but absent from the official 2.0/2.1 option lists.
    options = ["-I"] if version >= (3, 4) else ["-E"] if version >= (2, 2) else []
    site_option = [] if version < (1, 5) else ["-S"]
    return [interpreter, *options, *site_option, "-c", command]


def compiler_environment() -> dict[str, str]:
    # Host environment is unchanged. Older targets without -E must not inherit
    # PYTHONPATH, PYTHONHOME, optimization or interactive-startup settings.
    return {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("PYTHON")
    }


def compile_legacy_source(
    interpreter: str, version: tuple[int, int], source: str
) -> bytes:
    try:
        completed = subprocess.run(
            compiler_arguments(interpreter, version),
            input=source.encode("utf-8"),
            capture_output=True,
            timeout=30,
            check=False,
            env=compiler_environment(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DecompilationError("Target legacy compiler unavailable") from exc
    if completed.returncode:
        raise DecompilationError("Target interpreter compilation failed")
    hex_wire = version < (2, 2)
    wire_limit = (
        (3 if version == (1, 1) else 2) * MAX_INPUT_BYTES
        if hex_wire
        else 4 * ((MAX_INPUT_BYTES + 2) // 3)
    )
    if len(completed.stdout) > wire_limit:
        raise DecompilationError("Target compiler payload exceeds limit")
    try:
        payload = (
            bytes.fromhex(completed.stdout.decode("ascii"))
            if hex_wire
            else base64.b64decode(completed.stdout, validate=True)
        )
    except (ValueError, binascii.Error) as exc:
        encoding = "hex" if hex_wire else "base64"
        raise DecompilationError(
            f"Target compiler returned invalid {encoding}"
        ) from exc
    if not 8 <= len(payload) <= MAX_INPUT_BYTES:
        raise DecompilationError("Target compiler payload has invalid size")
    return payload
