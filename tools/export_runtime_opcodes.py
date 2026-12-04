"""Export patch/build-specific opcode facts from explicitly selected interpreters."""

import argparse
import json
import subprocess
from pathlib import Path

from pydecall.validation.interpreters import probe_interpreter

QUERY = """import dis,json,sys
table = getattr(dis, '_inline_cache_entries', None)
hasarg = getattr(dis, 'hasarg', None)
entries = []
for name, number in sorted(dis.opmap.items(), key=lambda item:(item[1], item[0])):
    cache = None
    if isinstance(table, dict):
        cache = table.get(name, 0)
    elif isinstance(table, (list, tuple)) and number < len(table):
        cache = table[number]
    entries.append({'name':name, 'number':number, 'pseudo':number>=256,
                    'has_argument':number in hasarg if hasarg is not None
                                   else number>=dis.HAVE_ARGUMENT,
                    'cache_entries':cache})
print(json.dumps({'release':list(sys.version_info[:3]), 'opcodes':entries}))
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interpreters", nargs="+", type=Path)
    parser.add_argument(
        "--per-build",
        action="store_true",
        help="Keep separate snapshots for each interpreter binary",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    directory = root / (
        "data/opcodes/builds" if args.per_build else "data/opcodes/releases"
    )
    directory.mkdir(parents=True, exist_ok=True)
    for executable in args.interpreters:
        identity = probe_interpreter(executable)
        if not (3, 9) <= identity.release[:2] <= (3, 15):
            raise ValueError("Runtime opcode export requires Python 3.9-3.15")
        result = subprocess.run(
            [str(executable.resolve()), "-I", "-S", "-c", QUERY],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
        catalog = json.loads(result.stdout)
        if catalog["release"] != list(identity.release):
            raise ValueError("Runtime release changed between probe and export")
        catalog.update(
            schema_version=1,
            provider="Target CPython dis.opmap",
            magic_hex=identity.magic_hex,
            build=identity.build,
            executable_sha256=identity.executable_sha256,
            scope="Exact build; base/pseudo opcodes; excludes adaptive variants",
            decompilation_coverage="Not established by opcode enumeration",
        )
        name = ".".join(map(str, identity.release))
        if args.per_build:
            name += "-" + identity.executable_sha256[:16]
        destination = directory / (name + ".json")
        if destination.exists():
            old = json.loads(destination.read_text(encoding="utf-8"))
            if old["executable_sha256"] != identity.executable_sha256:
                raise ValueError("A different build already occupies this release slot")
        destination.write_text(
            json.dumps(catalog, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(name, identity.magic_hex, len(catalog["opcodes"]), destination)


if __name__ == "__main__":
    main()
