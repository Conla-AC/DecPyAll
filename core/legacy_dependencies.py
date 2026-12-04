"""Initialize cyclic optional dependencies once before concurrent legacy work."""

import importlib
import sys
import threading
from contextlib import redirect_stdout

_lock = threading.RLock()
_ready = False


def ensure_legacy_dependencies():
    global _ready
    if _ready:
        return
    with _lock:
        if _ready:
            return
        # xdis and uncompyle6 import each other's submodules. Their first
        # imports must belong to one thread; normal requests remain parallel.
        # Redirect only this serialized first import, never concurrent renders.
        with redirect_stdout(sys.stderr):
            for name in (
                "xdis.magics",
                "xdis.unmarshal",
                "xdis.load",
                "uncompyle6.scanner",
                "uncompyle6.semantics.pysource",
            ):
                importlib.import_module(name)
        _ready = True
