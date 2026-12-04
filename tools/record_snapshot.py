"""Refresh the existing artifact roles from a verified worktree and evidence file."""

import argparse
import base64
import hashlib
import json
import tomllib
import zipfile
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--result", required=True)
    parser.add_argument("--next-action", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    checkpoint_path = root / ".state/checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    roles = {key: Path(value) for key, value in checkpoint["roles"].items()}
    for path in roles.values():
        if not path.resolve().is_relative_to(root / ".state"):
            raise ValueError("Artifact roles must remain inside the workspace state")
    baseline = roles["MODIFIED_FILE"].parent / "structure-baseline.zip"
    original_hash = hashlib.sha256(baseline.read_bytes()).hexdigest()
    with zipfile.ZipFile(baseline) as archive:
        original = {name: archive.read(name) for name in archive.namelist()}
    paths = list((root / "src").rglob("*.py"))
    paths += list((root / "tests").rglob("*.py"))
    paths += list((root / "tools").rglob("*.py"))
    paths += list((root / "data").rglob("*.json"))
    paths += [root / name for name in ("pyproject.toml", "README.md", ".gitignore")]
    modified = {path.relative_to(root).as_posix(): path.read_bytes() for path in paths}
    with zipfile.ZipFile(roles["MODIFIED_FILE"], "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(modified.items()):
            archive.writestr(name, data)
    patch = {
        "format": "pydecall-file-map-v1",
        "remove": sorted(set(original) - set(modified)),
        "write": {
            name: base64.b64encode(data).decode("ascii")
            for name, data in modified.items()
            if original.get(name) != data
        },
    }
    roles["DIFF_FILE"].write_text(json.dumps(patch, indent=2), encoding="utf-8")
    patch = json.loads(roles["DIFF_FILE"].read_text(encoding="utf-8"))
    reconstructed = {
        name: data for name, data in original.items() if name not in patch["remove"]
    }
    reconstructed.update(
        {name: base64.b64decode(data) for name, data in patch["write"].items()}
    )
    if reconstructed != modified:
        raise ValueError("Artifact patch reconstruction mismatch")
    with zipfile.ZipFile(roles["MODIFIED_FILE"]) as archive:
        if {name: archive.read(name) for name in archive.namelist()} != modified:
            raise ValueError("Modified artifact byte mismatch")
    if hashlib.sha256(baseline.read_bytes()).hexdigest() != original_hash:
        raise ValueError("Original baseline changed")
    with (root / "pyproject.toml").open("rb") as stream:
        version = tomllib.load(stream)["project"]["version"]
    with roles["VERIFICATION"].open("a", encoding="utf-8") as stream:
        stream.write(f"\nSNAPSHOT {version}\n")
        stream.write(args.evidence.read_text(encoding="utf-8"))
        stream.write("\nPatch reconstruction exact; ZIP/live bytes equal.\n")
        stream.write(
            "ROLLBACK: unexecuted after review denial; no restored result claimed.\n"
        )
        stream.write(f"Original baseline unchanged: SHA256={original_hash}\n")
        for role in ("MODIFIED_FILE", "DIFF_FILE", "ROLLBACK"):
            digest = hashlib.sha256(roles[role].read_bytes()).hexdigest()
            stream.write(f"{role}: {roles[role]} SHA256={digest}\n")
    checkpoint.update(
        version=version,
        last_confirmed_result=args.result,
        next_executable_action=args.next_action,
    )
    checkpoint_path.write_text(
        json.dumps(checkpoint, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    for name, path in roles.items():
        print(name, path.resolve(), len(path.read_bytes()))


if __name__ == "__main__":
    main()
