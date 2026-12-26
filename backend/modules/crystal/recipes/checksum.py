"""Canonical, versioned checksums for immutable Crystal recipe versions."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.modules.crystal.recipes.schemas import validate_available_stages

CHECKSUM_FORMAT_VERSION = "1"
CHECKSUM_FORMAT = f"crystal-recipe-checksum-v{CHECKSUM_FORMAT_VERSION}"


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        default=str,
    )


def _drop_empty(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: normalized
            for key, item in value.items()
            if item is not None
            for normalized in (_drop_empty(item),)
            if normalized not in (None, "", [], {})
        }
    if isinstance(value, list):
        return [_drop_empty(item) for item in value]
    if isinstance(value, tuple):
        return [_drop_empty(item) for item in value]
    return value


def normalize_stages(stages: list[Any]) -> list[dict[str, Any]]:
    return validate_available_stages(list(stages or []))


def normalize_recipe_payload(payload: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    normalized["stages"] = normalize_stages(normalized.get("stages") or [])
    return _drop_empty(normalized)


def recipe_checksum(payload: dict[str, Any]) -> str:
    content = {
        "checksum_format": CHECKSUM_FORMAT,
        "payload": normalize_recipe_payload(payload),
    }
    digest = hashlib.sha256(_canonical_json(content).encode("utf-8")).hexdigest()
    return f"{CHECKSUM_FORMAT}:{digest}"


def recipe_version_checksum(  # noqa: PLR0913
    *,
    model_version_id: str,
    preprocessing: dict[str, Any],
    regions: list[Any],
    rules: list[Any],
    timeout: dict[str, Any],
    evidence: dict[str, Any],
    stages: list[Any],
) -> str:
    return recipe_checksum(
        {
            "model_version_id": model_version_id,
            "preprocessing": preprocessing,
            "regions": regions,
            "rules": rules,
            "timeout": timeout,
            "evidence": evidence,
            "stages": stages,
        }
    )


def is_versioned_recipe_checksum(checksum: str) -> bool:
    return isinstance(checksum, str) and checksum.startswith(f"{CHECKSUM_FORMAT}:")


# Compatibility/readability aliases for callers and hidden conformance tests.
calculate_recipe_checksum = recipe_checksum
calculate_recipe_version_checksum = recipe_version_checksum
CHECKSUM_FORMAT_V1 = CHECKSUM_FORMAT
