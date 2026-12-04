"""Enumerate historical CPython opcode tables without importing target Python."""

from functools import cache

TARGET_VERSIONS = tuple(
    (major, minor)
    for major, maximum in ((1, 6), (2, 7), (3, 15))
    for minor in range(maximum + 1)
)


@cache
def _table(version: tuple[int, int]) -> dict:
    if version == (1, 2):
        from .historical import python12_table

        return python12_table()
    import xdis
    from xdis.op_imports import get_opcode_module

    result = {
        "python": ".".join(map(str, version)),
        "implementation": "CPython",
        "provider": f"xdis {xdis.__version__}",
        "decompilation_verified": False,
        "version_scope": {
            "kind": "minor_baseline",
            "patch_coverage": "unverified",
            "magic_variant_coverage": "unverified",
        },
    }
    try:
        if hasattr(xdis, "version_info") and hasattr(
            xdis.version_info, "PythonImplementation"
        ):
            module = get_opcode_module(
                version, xdis.version_info.PythonImplementation.CPython
            )
        else:
            module = get_opcode_module(version)
    except (KeyError, ImportError) as exc:
        return result | {"status": "missing", "reason": str(exc), "opcodes": []}
    entries = []
    for name, number in sorted(
        module.opmap.items(), key=lambda item: (item[1], item[0])
    ):
        # Numbers >=256 may describe pseudo instructions, not serialized opcodes.
        tags = [
            label
            for attribute, label in (
                ("hasconst", "constant"),
                ("hasname", "name"),
                ("haslocal", "local"),
                ("hasfree", "free"),
                ("hasjabs", "absolute_jump"),
                ("hasjrel", "relative_jump"),
                ("hascompare", "comparison"),
            )
            if number in getattr(module, attribute, ())
        ]
        hasarg = getattr(module, "hasarg", None)
        entries.append(
            {
                "number": number,
                "name": name,
                "pseudo": number >= 256,
                "has_argument": number in hasarg
                if hasarg is not None
                else number >= module.HAVE_ARGUMENT,
                "operand_kinds": tags,
            }
        )
    return result | {
        "status": "enumerated_unverified",
        "opcodes": entries,
        "wordcode": version >= (3, 6),
        "extended_arg_opcode": getattr(module, "EXTENDED_ARG", None),
        "limitations": [
            "Minor-version table only; magic-number and patch-level variants pending",
            "Stack effects, inline caches and instruction semantics not yet normalized",
            "Opcode enumeration is not evidence of successful decompilation",
        ],
    }


def inventory() -> list[dict]:
    """Return fresh JSON-safe records for all 31 explicitly targeted versions."""
    import copy

    return [copy.deepcopy(_table(version)) for version in TARGET_VERSIONS]
