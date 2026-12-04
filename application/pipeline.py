"""Load, translate and verify before publishing output."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from time import perf_counter

from pydecall.backends.native import translate
from pydecall.core.compat import dataclass
from pydecall.core.errors import DecompilationError
from pydecall.frontend.pyc import load_pyc
from pydecall.validation.recompile import verified_source


@dataclass(frozen=True, slots=True)
class Result:
    source: str
    backend: str
    verified: bool
    elapsed_seconds: float
    verification_interpreter: tuple[int, int, int] | None = None


def decompile(path: Path, *, workers=None, interpreter=None) -> Result:
    """Return only verified source from the native fast path."""
    path = Path(path)
    started = perf_counter()
    with path.open("rb") as stream:
        magic = stream.read(4)
    selected = interpreter or os.environ.get(
        f"PYDECALL_PYTHON_{sys.version_info.major}_{sys.version_info.minor}"
    )
    foreign_build = (
        selected and Path(selected).resolve() != Path(sys.executable).resolve()
    )
    if len(magic) == 4 and (magic != importlib.util.MAGIC_NUMBER or foreign_build):
        from pydecall.backends.modern import decompile_with_worker

        try:
            worker = decompile_with_worker(path, pool=workers, interpreter=interpreter)
        except DecompilationError:
            from pydecall.frontend.headers import inspect_pyc

            if inspect_pyc(path).versions != ((3, 8),):
                raise
            # 3.8 has two independently verified routes; neither publishes an
            # unchecked candidate when the other rejects a control-flow shape.
            from pydecall.backends.legacy import decompile_legacy

            source, release = decompile_legacy(
                path, interpreter=interpreter, with_identity=True
            )
            return Result(source, "uncompyle6", True, perf_counter() - started, release)
        if worker is not None:
            return Result(
                worker.source,
                "native-worker",
                True,
                perf_counter() - started,
                worker.verification_interpreter,
            )
        from pydecall.backends.legacy import decompile_legacy

        source, release = decompile_legacy(
            path, interpreter=interpreter, with_identity=True
        )
        return Result(source, "uncompyle6", True, perf_counter() - started, release)
    code = load_pyc(path)
    try:
        source = translate(code)
        source = verified_source(code, source)
    except (
        IndexError,
        SyntaxError,
        RecursionError,
        ValueError,
        TypeError,
        KeyError,
    ) as exc:
        raise DecompilationError("Malformed or unsupported bytecode") from exc
    if source is None:
        raise DecompilationError("Recompilation mismatch; source withheld")
    return Result(
        source, "native", True, perf_counter() - started, sys.version_info[:3]
    )


@dataclass(frozen=True, slots=True)
class BatchResult:
    path: Path
    result: Result | None
    error: str | None


def decompile_many(paths, *, interpreter=None):
    """Stream independent results while sharing matching interpreter workers."""
    from pydecall.backends.worker_pool import WorkerPool

    with WorkerPool() as workers:
        for path in paths:
            path = Path(path)
            try:
                yield BatchResult(
                    path,
                    decompile(path, workers=workers, interpreter=interpreter),
                    None,
                )
            except (OSError, DecompilationError) as exc:
                yield BatchResult(path, None, str(exc))
