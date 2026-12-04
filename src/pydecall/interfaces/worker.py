"""Bounded byte payload protocol for explicitly configured target interpreters."""

import base64
import hashlib
import importlib.util
import json
import sys

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.frontend.pyc import MAX_INPUT_BYTES, load_pyc_bytes
from pydecall.validation.recompile import verified_source
from pydecall.validation.worker_protocol import request_schema_is_valid

MAX_REQUEST_BYTES = 4 * ((MAX_INPUT_BYTES + 2) // 3) + 4096


def process_request(request) -> dict:
    """Verify one immutable input, without executing its program."""
    if not request_schema_is_valid(request):
        raise DecompilationError("Unsupported worker request schema")
    data = base64.b64decode(request["pyc_base64"], validate=True)
    digest = hashlib.sha256(data).hexdigest()
    if digest != request["input_sha256"]:
        raise DecompilationError("Worker input digest mismatch")
    code = load_pyc_bytes(data)
    source = translate(code)
    source = verified_source(code, source)
    if source is None:
        raise DecompilationError("Worker recompilation mismatch; source withheld")
    return {
        "schema": 1,
        "source": source,
        "verified": True,
        "verification_interpreter": list(sys.version_info[:3]),
        "magic_hex": importlib.util.MAGIC_NUMBER.hex(),
        "input_sha256": digest,
    }


def serve() -> int:
    """Process bounded JSON lines; a rejected candidate emits no source."""
    while True:
        wire = sys.stdin.buffer.readline(MAX_REQUEST_BYTES + 1)
        if not wire:
            return 0
        if len(wire) > MAX_REQUEST_BYTES or not wire.endswith(b"\n"):
            return 2
        try:
            response = process_request(json.loads(wire))
        except (
            DecompilationError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            SyntaxError,
            RecursionError,
        ) as exc:
            response = {"schema": 1, "verified": False, "error": str(exc)[:2000]}
        sys.stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
        sys.stdout.flush()


def main() -> int:
    """Compile-only worker; never execute the input or reconstructed program."""
    try:
        wire = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(wire) > MAX_REQUEST_BYTES:
            raise DecompilationError("Worker request exceeds limit")
        request = json.loads(wire)
        response = process_request(request)
        sys.stdout.write(json.dumps(response, ensure_ascii=True))
        return 0
    except (
        DecompilationError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        SyntaxError,
    ) as exc:
        print(f"pydecall worker: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
