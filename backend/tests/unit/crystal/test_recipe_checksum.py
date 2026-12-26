"""Canonical recipe checksum and legacy-read conformance."""

from backend.modules.crystal.recipes.checksum import (
    CHECKSUM_FORMAT,
    is_versioned_recipe_checksum,
    recipe_checksum,
)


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
    stages = [{"provider": "ocr", "options": {"engine": "fixture"}}]
    first = recipe_checksum(_payload(stages))
    second = recipe_checksum(_payload(stages))
    assert first == second
    assert is_versioned_recipe_checksum(first)
    assert first.startswith(CHECKSUM_FORMAT + ":")


def test_stage_order_and_content_changes_checksum():
    ocr = [{"provider": "ocr", "options": {"engine": "fixture"}}]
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
            "request": {"name": "edge"},
        }
    ]
    calibration_a = recipe_checksum(_payload(calibration))
    changed = _payload(calibration)
    changed["stages"][0]["calibration"]["calibration_version_id"] = "cal-b"
    assert calibration_a != recipe_checksum(changed)


def test_equivalent_payload_is_stable():
    first = _payload([{"provider": "ocr", "options": {"b": 2, "a": 1}}])
    second = _payload([{"provider": "ocr", "options": {"a": 1, "b": 2}}])
    assert recipe_checksum(first) == recipe_checksum(second)


def test_legacy_checksum_is_not_treated_as_versioned():
    assert not is_versioned_recipe_checksum("a" * 64)
