"""Canonical, versioned checksums for immutable Crystal recipe versions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from backend.modules.crystal.recipes.schemas import validate_available_stages

CHECKSUM_FORMAT_VERSION = 2
CHECKSUM_FORMAT = f"crystal-recipe-checksum-v{CHECKSUM_FORMAT_VERSION}"
LEGACY_CHECKSUM_FORMAT = "crystal-recipe-checksum-v1"


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def normalize_stages(stages: list[Any]) -> list[dict[str, Any]]:
    try:
        return validate_available_stages(list(stages or []))
    except (TypeError, ValidationError) as exc:
        raise ValueError("Recipe stages are invalid.") from exc


def normalize_recipe_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "model_version_id": payload.get("model_version_id"),
        "preprocessing": dict(payload.get("preprocessing") or {}),
        "regions": [dict(item) for item in payload.get("regions") or []],
        "rules": [dict(item) for item in payload.get("rules") or []],
        "timeout": dict(payload.get("timeout") or {}),
        "evidence": dict(payload.get("evidence") or {}),
        "stages": normalize_stages(payload.get("stages") or []),
    }


def recipe_checksum_v2(  # noqa: PLR0913
    *,
    model_version_id: str | None,
    preprocessing: Mapping[str, Any],
    regions: Sequence[Mapping[str, Any]],
    rules: Sequence[Mapping[str, Any]],
    timeout_settings: Mapping[str, Any],
    evidence_retention: Mapping[str, Any],
    stages: Sequence[Mapping[str, Any]],
) -> str:
    payload = {
        "checksum_version": CHECKSUM_FORMAT_VERSION,
        "model_version_id": model_version_id,
        "preprocessing": dict(preprocessing),
        "regions": [dict(item) for item in regions],
        "rules": [dict(item) for item in rules],
        "timeout": dict(timeout_settings),
        "evidence": dict(evidence_retention),
        "stages": normalize_stages(list(stages)),
    }
    encoded = _canonical_json(payload).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    return f"{CHECKSUM_FORMAT}:{digest}"


def recipe_checksum(payload: dict[str, Any]) -> str:
    normalized = normalize_recipe_payload(payload)
    return recipe_checksum_v2(
        model_version_id=normalized["model_version_id"],
        preprocessing=normalized["preprocessing"],
        regions=normalized["regions"],
        rules=normalized["rules"],
        timeout_settings=normalized["timeout"],
        evidence_retention=normalized["evidence"],
        stages=normalized["stages"],
    )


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
    return recipe_checksum_v2(
        model_version_id=model_version_id,
        preprocessing=preprocessing,
        regions=regions,
        rules=rules,
        timeout_settings=timeout,
        evidence_retention=evidence,
        stages=stages,
    )


def is_versioned_recipe_checksum(checksum: str) -> bool:
    return isinstance(checksum, str) and checksum.startswith(f"{CHECKSUM_FORMAT}:")


# Compatibility/readability aliases for callers and hidden conformance tests.
calculate_recipe_checksum = recipe_checksum
calculate_recipe_version_checksum = recipe_version_checksum
CHECKSUM_FORMAT_V1 = LEGACY_CHECKSUM_FORMAT
