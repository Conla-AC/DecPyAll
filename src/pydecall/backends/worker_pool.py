"""Explicitly scoped, bounded interpreter reuse for cross-version batches."""

import json
import queue
import subprocess
import threading
from pathlib import Path

from pydecall.core.errors import DecompilationError
from pydecall.frontend.pyc import MAX_INPUT_BYTES

MAX_RESPONSE_BYTES = 4 * MAX_INPUT_BYTES + 8192


class _Worker:
    def __init__(self, executable: Path):
        bootstrap = (
            "import sys; sys.path.insert(0,sys.argv[1]); "
            "from pydecall.interfaces.worker import serve; "
            "raise SystemExit(serve())"
        )
        self.process = subprocess.Popen(
            [
                str(executable),
                "-I",
                "-S",
                "-c",
                bootstrap,
                str(Path(__file__).resolve().parents[2]),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.lock = threading.Lock()
        self.responses = queue.Queue(maxsize=1)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            while True:
                line = self.process.stdout.readline(MAX_RESPONSE_BYTES + 1)
                if not line:
                    self.responses.put(
                        DecompilationError("Target worker closed its output")
                    )
                    return
                if len(line) > MAX_RESPONSE_BYTES or not line.endswith(b"\n"):
                    self.responses.put(
                        DecompilationError("Target worker response exceeds limit")
                    )
                    return
                self.responses.put(line)
        except (OSError, ValueError) as exc:
            self.responses.put(
                DecompilationError(f"Target worker transport failed: {exc}")
            )

    def call(self, request, timeout):
        with self.lock:
            try:
                self.process.stdin.write(json.dumps(request).encode("ascii") + b"\n")
                self.process.stdin.flush()
                response = self.responses.get(timeout=timeout)
                if isinstance(response, Exception):
                    raise response
                return json.loads(response)
            except queue.Empty as exc:
                raise DecompilationError("Target worker timed out") from exc
            except (OSError, ValueError, TypeError) as exc:
                raise DecompilationError(
                    f"Target worker transport failed: {exc}"
                ) from exc

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.process.stdin:
            self.process.stdin.close()
        self.reader.join(timeout=1)
        if self.process.stdout:
            self.process.stdout.close()


class WorkerPool:
    """Own workers for one batch; no global processes or source-result cache.

    Each request is independently translated and recompiled. An unsupported file
    does not poison later requests. Transport failures discard the worker.
    """

    def __init__(self, *, timeout: float = 30, max_workers: int = 4):
        if timeout <= 0 or max_workers < 1:
            raise ValueError("Worker timeout and limit must be positive")
        self.timeout = timeout
        self.max_workers = max_workers
        self._workers = {}
        self._lock = threading.RLock()
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def call(self, executable: Path, request: dict) -> dict:
        resolved = executable.resolve(strict=True)
        stat = resolved.stat()
        key = (str(resolved), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
        with self._lock:
            if self._closed:
                raise DecompilationError("Worker pool is closed")
            if key not in self._workers:
                if len(self._workers) >= self.max_workers:
                    oldest = next(iter(self._workers))
                    self._workers.pop(oldest).close()
                self._workers[key] = _Worker(resolved)
            worker = self._workers[key]
            try:
                return worker.call(request, self.timeout)
            except DecompilationError:
                self._workers.pop(key, None)
                worker.close()
                raise

    def close(self):
        with self._lock:
            self._closed = True
            for worker in self._workers.values():
                worker.close()
            self._workers.clear()
