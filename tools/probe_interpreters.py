"""Record patch-level identities for explicitly selected fixture interpreters."""

import argparse
import json
from pathlib import Path

from pydecall.validation.interpreters import probe_interpreter


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interpreters", nargs="+", type=Path)
    args = parser.parse_args()
    records = [probe_interpreter(path).as_dict() for path in args.interpreters]
    report = {
        "schema_version": 1,
        "scope": "Explicitly selected interpreters, not inferred PYC source releases",
        "decompilation_coverage": "Not established by this probe",
        "interpreters": records,
    }
    destination = Path(__file__).resolve().parent.parent / ".state/interpreters.json"
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(destination)
    for record in records:
        print(
            "release="
            + ".".join(map(str, record["release"]))
            + "; magic="
            + record["magic_hex"]
        )


if __name__ == "__main__":
    main()
