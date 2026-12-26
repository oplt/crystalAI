"""Canonical recipe checksum and legacy-read conformance."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.recipes import service as recipe_service
from backend.modules.crystal.recipes.checksum import (
    CHECKSUM_FORMAT,
    is_versioned_recipe_checksum,
    recipe_checksum,
    recipe_checksum_v2,
)
from backend.modules.crystal.recipes.schemas import validate_available_stages


def _payload(stages):
    return {
        "model_version_id": "primary",
        "preprocessing": {"resize": "stretch"},
        "regions": [],
        "rules": [],
        "timeout": {},
        "evidence": {},
        "stages": stages,
    }


def test_checksum_format_is_explicit_and_stable():
    stages = [{"provider": "ocr", "options": {"language": "eng"}}]
    first = recipe_checksum(_payload(stages))
    second = recipe_checksum(_payload(stages))
    assert first == second
    assert is_versioned_recipe_checksum(first)
    assert first.startswith(CHECKSUM_FORMAT + ":")


def test_stage_order_and_content_changes_checksum():
    ocr = [{"provider": "ocr", "options": {"language": "eng"}}]
    anomaly = [
        {
            "provider": "anomaly",
            "artifacts": [{"model_version_id": "artifact", "checksum": "a" * 64}],
            "signature": {
                "input_name": "images",
                "output_name": "score",
                "input_shape": [1, 3, 8, 8],
                "output_shape": [1, 1],
            },
        }
    ]
    base = recipe_checksum(_payload(ocr + anomaly))
    assert base != recipe_checksum(_payload(anomaly + ocr))
    assert base != recipe_checksum(_payload(ocr))


def test_artifact_and_calibration_changes_checksum():
    artifact_stage = [
        {
            "provider": "anomaly",
            "artifacts": [{"model_version_id": "artifact-a", "checksum": "a" * 64}],
            "signature": {
                "input_name": "images",
                "output_name": "score",
                "input_shape": [1, 3, 8, 8],
                "output_shape": [1, 1],
            },
        }
    ]
    artifact_a = recipe_checksum(_payload(artifact_stage))
    changed = _payload(artifact_stage)
    changed["stages"][0]["artifacts"][0]["checksum"] = "b" * 64
    assert artifact_a != recipe_checksum(changed)

    calibration = [
        {
            "provider": "measurement",
            "calibration": {"calibration_version_id": "cal-a", "calibration_checksum": "c" * 64},
            "request": {"points": [[1, 2], [3, 4]], "roi": [0, 0, 10, 10]},
        }
    ]
    calibration_a = recipe_checksum(_payload(calibration))
    changed = _payload(calibration)
    changed["stages"][0]["calibration"]["calibration_version_id"] = "cal-b"
    assert calibration_a != recipe_checksum(changed)
    changed = _payload(calibration)
    changed["stages"][0]["calibration"]["calibration_checksum"] = "d" * 64
    assert calibration_a != recipe_checksum(changed)


def test_equivalent_payload_is_stable():
    first = _payload([{"provider": "ocr", "options": {"language": "eng"}}])
    second = _payload([{"provider": "ocr", "options": {"language": "eng"}}])
    first["preprocessing"] = {"b": 2, "a": 1}
    second["preprocessing"] = {"a": 1, "b": 2}
    assert recipe_checksum(first) == recipe_checksum(second)


def test_legacy_checksum_is_not_treated_as_versioned():
    assert not is_versioned_recipe_checksum("a" * 64)
    assert not is_versioned_recipe_checksum(f"crystal-recipe-checksum-v1:{'a' * 64}")


def test_checksum_rejects_non_finite_json_values():
    with pytest.raises(ValueError, match="Out of range float values"):
        recipe_checksum_v2(
            model_version_id="primary",
            preprocessing={"threshold": float("nan")},
            regions=[],
            rules=[],
            timeout_settings={},
            evidence_retention={},
            stages=[],
        )


@pytest.mark.asyncio
async def test_stage_references_are_normalized_to_approved_server_records(monkeypatch):
    artifact = SimpleNamespace(
        status="approved",
        checksum="a" * 64,
        version="artifact-v2",
    )
    calibration = SimpleNamespace(
        id="calibration-v2",
        checksum="b" * 64,
        station_id="station-1",
        camera_id="camera-1",
        lens_id="lens-1",
    )
    monkeypatch.setattr(recipe_service, "get_version", AsyncMock(return_value=artifact))
    monkeypatch.setattr(
        recipe_service.calibration_service,
        "get_approved_calibration_record",
        AsyncMock(return_value=calibration),
    )
    stages = validate_available_stages(
        [
            {
                "provider": "anomaly",
                "artifacts": [
                    {
                        "model_version_id": "artifact-id",
                        "checksum": "a" * 64,
                    }
                ],
                "signature": {
                    "input_name": "images",
                    "output_name": "score",
                    "input_shape": [1, 3, 224, 224],
                    "output_shape": [1, 1],
                },
            },
            {
                "provider": "measurement",
                "calibration": {"calibration_version_id": "calibration-v2"},
                "request": {
                    "points": [[1, 2], [3, 4]],
                    "roi": [0, 0, 10, 10],
                },
            },
        ]
    )

    normalized = await recipe_service._resolve_immutable_stage_references(AsyncMock(), stages)

    assert normalized[0]["artifacts"][0] == {
        "key": "model",
        "model_version_id": "artifact-id",
        "model_version": "artifact-v2",
        "checksum": "a" * 64,
        "task": "anomaly",
    }
    assert normalized[1]["calibration"] == {
        "calibration_version_id": "calibration-v2",
        "calibration_checksum": "b" * 64,
        "station_id": "station-1",
        "camera_id": "camera-1",
        "lens_id": "lens-1",
    }
