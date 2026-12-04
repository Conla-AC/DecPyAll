"""Strict protocol validation; a reported success must match exact input identity."""

from __future__ import annotations

from pydecall.core.errors import DecompilationError


def request_schema_is_valid(request) -> bool:
    return (
        isinstance(request, dict)
        and type(request.get("schema")) is int
        and request["schema"] == 1
    )


def checked_response(
    response, *, digest: str, magic: str, release: tuple[int, int, int]
) -> str:
    if not isinstance(response, dict):
        raise DecompilationError("Target worker response must be an object")
    actual_release = response.get("verification_interpreter")
    if (
        type(response.get("schema")) is not int
        or response["schema"] != 1
        or response.get("verified") is not True
        or response.get("input_sha256") != digest
        or response.get("magic_hex") != magic
        or not isinstance(actual_release, list)
        or len(actual_release) != 3
        or any(type(value) is not int for value in actual_release)
        or actual_release != list(release)
        or not isinstance(response.get("source"), str)
    ):
        raise DecompilationError("Target worker identity/input verification mismatch")
    return response["source"]
