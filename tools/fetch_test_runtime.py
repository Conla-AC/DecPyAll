"""Fetch pinned official embedded CPython packages for authorized fixture tests."""

import argparse
import hashlib
import time
import urllib.request
import zipfile
from pathlib import Path

PACKAGES = {
    "3.14.10": "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159",
    "3.15.2": "d012f3aa29cf07436dae8aea1fec0fd195c2612a0b059b1f915ae0afb9ad1f62",
}
MAX_DOWNLOAD = 32 * 1024 * 1024


def extract_verified(archive: Path, target: Path, expected: str) -> Path:
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise ValueError("Official SHA256 mismatch; package must not be used")
    target = target.resolve()
    with zipfile.ZipFile(archive) as package:
        if sum(item.file_size for item in package.infolist()) > 100 * 1024 * 1024:
            raise ValueError("Unexpected uncompressed package size")
        for item in package.infolist():
            if not (target / item.filename).resolve().is_relative_to(target):
                raise ValueError("Unsafe archive member")
        if target.exists():
            for item in package.infolist():
                if item.is_dir():
                    continue
                existing = target / item.filename
                if not existing.is_file() or existing.read_bytes() != package.read(
                    item
                ):
                    raise ValueError("Existing runtime differs from official package")
        else:
            target.mkdir(parents=True)
            package.extractall(target)
    return target / "python.exe"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", choices=PACKAGES)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    name = f"python-{args.version}-embed-amd64.zip"
    destination = root / ".state/downloads" / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    expected = PACKAGES[args.version]
    if not destination.exists():
        url = f"https://www.python.org/ftp/python/{args.version}/{name}"
        partial = destination.with_suffix(destination.suffix + ".part")
        started, count = time.monotonic(), 0
        with urllib.request.urlopen(url, timeout=30) as response:
            with partial.open("wb") as stream:
                while block := response.read(1024 * 1024):
                    count += len(block)
                    if count > MAX_DOWNLOAD or time.monotonic() - started > 300:
                        raise ValueError("Download size/deadline exceeded")
                    stream.write(block)
                    print(f"downloaded={count}", flush=True)
        actual = hashlib.sha256(partial.read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError("Official SHA256 mismatch; package must not be used")
        partial.replace(destination)
    executable = extract_verified(
        destination, root / f".state/interpreters/cpython-{args.version}", expected
    )
    print(f"archive={destination}; SHA256={expected}")
    print(f"runtime={executable}")


if __name__ == "__main__":
    main()
