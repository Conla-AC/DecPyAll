"""Export the reproducible opcode catalog: python tools/export_opcodes.py."""

import json
from pathlib import Path

from pydecall.frontend.opcodes import inventory


def main() -> None:
    destination = Path(__file__).resolve().parent.parent / "data/opcodes"
    destination.mkdir(parents=True, exist_ok=True)
    records = inventory()
    for record in records:
        (destination / (record["python"] + ".json")).write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    summary = {
        "schema_version": 1,
        "target": "CPython 1.0 through 3.15",
        "total_versions": len(records),
        "enumerated": [r["python"] for r in records if r["opcodes"]],
        "missing": [r["python"] for r in records if not r["opcodes"]],
    }
    (destination / "index.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
