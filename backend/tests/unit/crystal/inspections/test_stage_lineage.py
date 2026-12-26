from typing import Any

import pytest
from backend.modules.crystal.inspections.schemas import (
    StageLineageError,
    validate_stage_lineage,
)


def _calibration(identifier: str, checksum: str) -> dict[str, Any]:
    return {
        "calibration_version_id": identifier,
        "calibration_checksum": checksum,
        "version": "1",
        "status": "approved",
    }


def _manifest(*, multiple_calibrations: bool = False) -> dict[str, Any]:
    first = _calibration("calibration-1", "1" * 64)
    second = _calibration("calibration-2", "2" * 64)
    stage: dict[str, Any] = {
        "provider": "measurement",
        "request": {"name": "edge"},
    }
    if multiple_calibrations:
        stage["calibrations"] = [first, second]
    else:
        stage["calibration"] = first
    stages = [stage]
    if not multiple_calibrations:
        stages.append(
            {
                "provider": "measurement",
                "calibration": second,
                "request": {"name": "width"},
            }
        )
    return {
        "contract_version": "1.0",
        "recipe_version_id": "recipe-1",
        "recipe_checksum": f"crystal-recipe-checksum-v1:{'a' * 64}",
        "model_id": "model-1",
        "model_version": "v1",
        "model_version_id": "model-version-1",
        "model_checksum": "b" * 64,
        "attempt_generation": 1,
        "transforms": [
            {
                "kind": "resize",
                "reversible": True,
                "scale_x": 2.0,
                "scale_y": 2.0,
            }
        ],
        "stages": stages,
    }


def _stage(calibration: dict[str, Any], value: float) -> dict[str, Any]:
    return {
        "provider": "measurement",
        "model_version_id": "model-version-1",
        "model_version": "v1",
        "model_checksum": "b" * 64,
        "calibration_version_id": calibration["calibration_version_id"],
        "calibration_checksum": calibration["calibration_checksum"],
        "detections": [
            {
                "class_id": 0,
                "class_name": "measurement",
                "confidence": 1.0,
                "bbox": [0.0, 0.0, 10.0, 10.0],
                "measurements": {
                    "edge_length": value,
                    "edge_length_uncertainty": 0.1,
                    "edge_length_coverage_probability": 0.95,
                },
            }
        ],
        "measurements": [
            {
                "method": "edge_length",
                "value": value,
                "unit": "mm",
                "uncertainty": 0.1,
                "coverage_probability": 0.95,
                "points_px": [[0.0, 0.0], [10.0, 0.0]],
                "roi": [0.0, 0.0, 10.0, 10.0],
                "calibration_version_id": calibration["calibration_version_id"],
                "calibration_version": calibration.get("version", "1"),
                "calibration_checksum": calibration["calibration_checksum"],
                "station_id": "station-1",
                "camera_id": "camera-1",
                "lens_id": "lens-1",
            }
        ],
    }


def test_stage_lineage_preserves_all_calibration_references() -> None:
    manifest = _manifest()
    calibrations = [
        manifest["stages"][0]["calibration"],
        manifest["stages"][1]["calibration"],
    ]
    stage_results = [_stage(calibrations[0], 1.0), _stage(calibrations[1], 2.0)]

    stages, lineage, retained = validate_stage_lineage(
        stage_results=stage_results,
        lineage={},
        manifest=manifest,
        attempt_generation=1,
    )

    assert len(stages) == 2
    assert [item["calibration_version_id"] for item in retained] == [
        "calibration-1",
        "calibration-2",
    ]
    assert lineage["recipe_checksum"] == manifest["recipe_checksum"]
    assert lineage["contract_version"] == "1.0"
    assert lineage["attempt_generation"] == 1
    assert lineage["transforms"] == manifest["transforms"]
    assert [item["calibrations"][0]["calibration_version_id"] for item in stages] == [
        "calibration-1",
        "calibration-2",
    ]


def test_stage_lineage_preserves_multiple_references_on_one_stage() -> None:
    manifest = _manifest(multiple_calibrations=True)
    calibrations = manifest["stages"][0]["calibrations"]
    stage = _stage(calibrations[0], 1.0)
    stage["calibrations"] = calibrations

    stages, _lineage, retained = validate_stage_lineage(
        stage_results=[stage], lineage={}, manifest=manifest, attempt_generation=1
    )

    assert [item["calibration_version_id"] for item in stages[0]["calibrations"]] == [
        "calibration-1",
        "calibration-2",
    ]
    assert len(retained) == 2


def test_lineage_transforms_must_match_the_admitted_manifest() -> None:
    manifest = _manifest()
    stage_results = [
        _stage(manifest["stages"][0]["calibration"], 1.0),
        _stage(manifest["stages"][1]["calibration"], 2.0),
    ]

    with pytest.raises(StageLineageError, match="transforms"):
        validate_stage_lineage(
            stage_results=stage_results,
            lineage={"transforms": [{"kind": "crop", "reversible": True}]},
            manifest=manifest,
            attempt_generation=1,
        )


def test_stage_model_identity_cannot_be_overwritten_by_manifest_normalization() -> None:
    manifest = _manifest()
    stage_results = [
        _stage(manifest["stages"][0]["calibration"], 1.0),
        _stage(manifest["stages"][1]["calibration"], 2.0),
    ]
    stage_results[0]["model_version_id"] = "unadmitted-model"

    with pytest.raises(StageLineageError, match="model lineage"):
        validate_stage_lineage(
            stage_results=stage_results,
            lineage={},
            manifest=manifest,
            attempt_generation=1,
        )


def test_stage_calibration_summary_must_match_admitted_reference() -> None:
    manifest = _manifest()
    stage_results = [
        _stage(manifest["stages"][0]["calibration"], 1.0),
        _stage(manifest["stages"][1]["calibration"], 2.0),
    ]
    stage_results[0]["calibration_version_id"] = "unadmitted-calibration"

    with pytest.raises(StageLineageError, match="calibration lineage"):
        validate_stage_lineage(
            stage_results=stage_results,
            lineage={},
            manifest=manifest,
            attempt_generation=1,
        )


def test_stage_reference_metadata_must_match_admitted_manifest() -> None:
    manifest = _manifest()
    calibration = manifest["stages"][0]["calibration"]
    stage = _stage(calibration, 1.0)
    stage["calibrations"] = [
        {
            **calibration,
            "version": "unadmitted-version",
        }
    ]

    with pytest.raises(StageLineageError, match="calibration metadata"):
        validate_stage_lineage(
            stage_results=[stage, _stage(manifest["stages"][1]["calibration"], 2.0)],
            lineage={},
            manifest=manifest,
            attempt_generation=1,
        )


def test_manifest_attempt_generation_must_match_persisted_attempt() -> None:
    manifest = _manifest()

    with pytest.raises(StageLineageError, match="attempt_generation"):
        validate_stage_lineage(
            stage_results=[],
            lineage={},
            manifest=manifest,
            attempt_generation=2,
            allow_empty=True,
        )


def test_error_can_persist_empty_stage_evidence_with_manifest() -> None:
    manifest = _manifest()

    stages, lineage, retained = validate_stage_lineage(
        stage_results=[],
        lineage={},
        manifest=manifest,
        attempt_generation=1,
        allow_empty=True,
    )

    assert stages == []
    assert retained == []
    assert lineage["stages"] == []
    assert lineage["recipe_checksum"] == manifest["recipe_checksum"]


def test_nonempty_stage_results_still_require_an_admitted_manifest() -> None:
    with pytest.raises(StageLineageError, match="admitted stage manifest"):
        validate_stage_lineage(
            stage_results=[{"provider": "ocr", "ocr": [{"text": "ok"}]}],
            lineage={},
            manifest=None,
        )


def test_stage_lineage_preserves_multiple_artifact_references() -> None:
    artifacts = [
        {
            "key": f"model-{index}",
            "model_version_id": f"artifact-{index}",
            "model_version": "v1",
            "checksum": str(index) * 64,
            "status": "approved",
        }
        for index in (1, 2)
    ]
    manifest = _manifest()
    manifest["stages"] = [{"provider": "anomaly", "artifacts": artifacts, "signature": {}}]
    stage = {
        "provider": "anomaly",
        "artifacts": artifacts,
        "model_version_id": "artifact-1",
        "model_version": "v1",
        "model_checksum": "1" * 64,
    }

    stages, _lineage, _retained = validate_stage_lineage(
        stage_results=[stage], lineage={}, manifest=manifest, attempt_generation=1
    )

    assert [item["model_version_id"] for item in stages[0]["artifacts"]] == [
        "artifact-1",
        "artifact-2",
    ]


def test_duplicate_artifact_references_are_not_collapsed() -> None:
    artifact = {
        "model_version_id": "artifact-1",
        "model_version": "v1",
        "checksum": "1" * 64,
    }
    manifest = _manifest()
    manifest["stages"] = [{"provider": "anomaly", "artifacts": [artifact], "signature": {}}]

    with pytest.raises(StageLineageError, match="artifact lineage"):
        validate_stage_lineage(
            stage_results=[{"provider": "anomaly", "artifacts": [artifact, artifact]}],
            lineage={},
            manifest=manifest,
            attempt_generation=1,
        )


@pytest.mark.parametrize(
    "stage",
    [
        {"provider": "unknown"},
        {"provider": "ocr", "ocr": [{"text": "ok"}], "measurements": [{"value": 1}]},
        {"provider": "measurement"},
        {
            "provider": "measurement",
            "detections": [{"class_id": 1, "class_name": "unexpected", "confidence": 0.9}],
            "measurements": [{"value": 1}],
        },
        {"provider": "ocr", "ocr": [{"text": "ok"}], "detections": [{"class_id": 1}]},
        {
            "provider": "anomaly",
            "calibration_version_id": "unadmitted-calibration",
            "calibration_checksum": "c" * 64,
        },
    ],
)
def test_unknown_or_inconsistent_stage_outputs_are_rejected(stage) -> None:
    manifest = _manifest()
    manifest["stages"] = [{"provider": stage["provider"], "options": {}}]

    with pytest.raises(StageLineageError):
        validate_stage_lineage(
            stage_results=[stage], lineage={}, manifest=manifest, attempt_generation=1
        )


def test_malformed_manifest_references_are_rejected() -> None:
    manifest = _manifest()
    manifest["stages"] = [{"provider": "ocr", "artifacts": "not-a-list"}]
    ocr_output = {
        "text": "ok",
        "confidence": 0.9,
        "engine_version": "5.3.0",
        "language": "eng",
        "accepted": True,
        "confidence_threshold": 0.5,
    }

    with pytest.raises(StageLineageError, match="artifact references"):
        validate_stage_lineage(
            stage_results=[
                {
                    "provider": "ocr",
                    "detections": [
                        {
                            "class_id": 0,
                            "class_name": "ocr",
                            "confidence": 0.9,
                            "bbox": [0.0, 0.0, 1.0, 1.0],
                            "text": "ok",
                            "text_confidence": 0.9,
                        }
                    ],
                    "ocr": [ocr_output],
                }
            ],
            lineage={},
            manifest=manifest,
            attempt_generation=1,
        )


def test_lineage_cannot_invent_manifest_metadata() -> None:
    manifest = _manifest()
    del manifest["recipe_checksum"]
    stage_results = [
        _stage(manifest["stages"][0]["calibration"], 1.0),
        _stage(manifest["stages"][1]["calibration"], 2.0),
    ]

    with pytest.raises(StageLineageError, match="recipe_checksum"):
        validate_stage_lineage(
            stage_results=stage_results,
            lineage={"recipe_checksum": "invented"},
            manifest=manifest,
            attempt_generation=1,
        )


def test_lineage_cannot_change_stage_outputs() -> None:
    manifest = _manifest()
    stage_results = [
        _stage(manifest["stages"][0]["calibration"], 1.0),
        _stage(manifest["stages"][1]["calibration"], 2.0),
    ]
    supplied = [dict(stage) for stage in stage_results]
    supplied[0]["measurements"] = [{"method": "edge", "value": 999}]

    with pytest.raises(StageLineageError, match="measurements"):
        validate_stage_lineage(
            stage_results=stage_results,
            lineage={"stages": supplied},
            manifest=manifest,
            attempt_generation=1,
        )


def test_lineage_stage_rejects_unknown_output_fields() -> None:
    manifest = _manifest()
    stage_results = [
        _stage(manifest["stages"][0]["calibration"], 1.0),
        _stage(manifest["stages"][1]["calibration"], 2.0),
    ]
    supplied = [dict(stage) for stage in stage_results]
    supplied[0]["untyped_output"] = {"value": "unknown"}

    with pytest.raises(StageLineageError, match="unsupported fields"):
        validate_stage_lineage(
            stage_results=stage_results,
            lineage={"stages": supplied},
            manifest=manifest,
            attempt_generation=1,
        )
