"""Focused unit coverage for recipe dependency eligibility."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.recipes import eligibility
from backend.modules.crystal.recipes.checksum import recipe_version_checksum
from backend.modules.crystal.recipes.eligibility import validate_recipe_eligibility
from fastapi import HTTPException


def recipe(*, stages=None):
    stages = stages or []
    values = {
        "model_version_id": "primary",
        "preprocessing_json": {},
        "regions_of_interest_json": [],
        "rules_json": [],
        "timeout_settings_json": {},
        "evidence_retention_json": {},
        "stages_json": stages,
    }
    try:
        checksum = recipe_version_checksum(
            model_version_id=values["model_version_id"],
            preprocessing=values["preprocessing_json"],
            regions=values["regions_of_interest_json"],
            rules=values["rules_json"],
            timeout=values["timeout_settings_json"],
            evidence=values["evidence_retention_json"],
            stages=stages,
        )
    except ValueError:
        checksum = "legacy"
    return SimpleNamespace(**values, checksum=checksum, checksum_version=2)


def approved_model(*, task="object_detection", checksum="a" * 64, status="approved", **metadata):
    return SimpleNamespace(
        status=status,
        checksum=checksum,
        validation_error=None,
        metadata_json={"task": task, **metadata},
        version="1",
    )


def mock_db(*versions):
    return SimpleNamespace(scalar=AsyncMock(side_effect=list(versions)))


@pytest.mark.asyncio
async def test_supported_empty_stage_recipe_passes_eligibility():
    db = mock_db(approved_model())
    await validate_recipe_eligibility(db, recipe())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("task", "signature"),
    [
        (
            "anomaly",
            {
                "input_name": "image",
                "output_name": "score",
                "input_shape": [1, 3, 224, 224],
                "output_shape": [1, 1],
            },
        ),
        (
            "segmentation",
            {
                "input_name": "image",
                "output_name": "mask",
                "input_shape": [1, 3, 224, 224],
                "output_shape": [1, 1, 224, 224],
            },
        ),
        (
            "classification",
            {
                "input_name": "image",
                "output_name": "scores",
                "input_shape": [1, 3, 224, 224],
                "output_shape": [1, 3],
                "num_classes": 3,
                "class_names": ["good", "scratch", "dent"],
            },
        ),
    ],
)
async def test_supported_primary_vision_tasks_pass_eligibility(task, signature):
    db = mock_db(approved_model(task=task, signature=signature))
    await validate_recipe_eligibility(db, recipe())


@pytest.mark.asyncio
async def test_stage_recipe_requires_fresh_worker_engine_capability():
    camera = SimpleNamespace(
        id="camera",
        station_id="station",
        last_heartbeat_at=datetime.now(UTC),
        health_json={
            "engine_capabilities": {
                "ocr": {
                    "name": "ocr",
                    "available": True,
                    "version": "5.3.0",
                }
            }
        },
    )
    db = mock_db(approved_model())
    db.scalar = AsyncMock(return_value=approved_model())
    db.execute = AsyncMock(
        return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [camera]))
    )
    await validate_recipe_eligibility(
        db,
        recipe(stages=[{"provider": "ocr", "options": {}}]),
        station_id="station",
        camera_id="camera",
    )
    await validate_recipe_eligibility(
        db,
        recipe(stages=[{"provider": "ocr", "options": {}}]),
        station_id="station",
        lock=True,
    )

    camera.health_json["engine_capabilities"]["ocr"]["available"] = False
    with pytest.raises(HTTPException, match="required recipe engines"):
        await validate_recipe_eligibility(
            db,
            recipe(stages=[{"provider": "ocr", "options": {}}]),
            station_id="station",
            camera_id="camera",
        )


@pytest.mark.asyncio
async def test_stage_recipe_rejects_stale_worker_engine_capability():
    camera = SimpleNamespace(
        id="camera",
        station_id="station",
        last_heartbeat_at=datetime.now(UTC) - timedelta(minutes=10),
        health_json={
            "engine_capabilities": {
                "ocr": {
                    "name": "ocr",
                    "available": True,
                    "version": "5.3.0",
                }
            }
        },
    )
    db = mock_db(approved_model())
    db.scalar = AsyncMock(return_value=approved_model())
    db.execute = AsyncMock(
        return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [camera]))
    )
    with pytest.raises(HTTPException, match="required recipe engines"):
        await validate_recipe_eligibility(
            db,
            recipe(stages=[{"provider": "ocr", "options": {}}]),
            station_id="station",
            camera_id="camera",
        )


@pytest.mark.asyncio
async def test_legacy_checksum_is_compared_without_recomputing():
    version = recipe()
    version.checksum = "legacy-stored-digest"
    version.checksum_version = 1

    await validate_recipe_eligibility(mock_db(approved_model()), version)


@pytest.mark.asyncio
async def test_unknown_checksum_version_is_rejected():
    version = recipe()
    version.checksum_version = 99

    with pytest.raises(HTTPException, match="checksum format version"):
        await validate_recipe_eligibility(mock_db(), version)


@pytest.mark.asyncio
async def test_unvalidated_stage_artifact_is_rejected():
    artifact_checksum = "b" * 64
    stages = [
        {
            "provider": "anomaly",
            "artifacts": [
                {
                    "model_version_id": "artifact",
                    "checksum": artifact_checksum,
                }
            ],
            "signature": {
                "input_name": "image",
                "output_name": "score",
                "input_shape": [1, 3, 224, 224],
            },
        }
    ]
    db = mock_db(approved_model(), approved_model(task="anomaly", status="uploaded"))
    with pytest.raises(HTTPException, match="not approved"):
        await validate_recipe_eligibility(db, recipe(stages=stages))


@pytest.mark.asyncio
async def test_stage_artifact_checksum_mismatch_is_rejected():
    stages = [
        {
            "provider": "anomaly",
            "artifacts": [{"model_version_id": "artifact", "checksum": "b" * 64}],
            "signature": {
                "input_name": "image",
                "output_name": "score",
                "input_shape": [1, 3, 224, 224],
            },
        }
    ]
    db = mock_db(
        approved_model(),
        approved_model(
            task="anomaly",
            checksum="c" * 64,
            signature={
                "input_name": "image",
                "output_name": "score",
                "input_shape": [1, 3, 224, 224],
            },
        ),
    )
    with pytest.raises(HTTPException, match="checksum"):
        await validate_recipe_eligibility(db, recipe(stages=stages))


@pytest.mark.asyncio
async def test_stage_signature_must_match_validation_evidence():
    artifact_checksum = "b" * 64
    stages = [
        {
            "provider": "anomaly",
            "artifacts": [{"model_version_id": "artifact", "checksum": artifact_checksum}],
            "signature": {
                "input_name": "image",
                "output_name": "score",
                "input_shape": [1, 3, 224, 224],
            },
        }
    ]
    db = mock_db(
        approved_model(),
        approved_model(
            task="anomaly",
            checksum=artifact_checksum,
            signature={
                "input_name": "image",
                "output_name": "score",
                "input_shape": [1, 3, 8, 8],
            },
        ),
    )
    with pytest.raises(HTTPException, match="signature"):
        await validate_recipe_eligibility(db, recipe(stages=stages))


@pytest.mark.asyncio
async def test_test_only_primary_artifact_obeys_deployment_policy():
    db = mock_db(approved_model(test_only=True))
    with pytest.raises(HTTPException, match="Test-only"):
        await validate_recipe_eligibility(db, recipe())


@pytest.mark.asyncio
async def test_unknown_stage_is_rejected_by_stage_contract():
    db = mock_db(approved_model())
    with pytest.raises(HTTPException, match="invalid"):
        await validate_recipe_eligibility(db, recipe(stages=[{"provider": "unknown"}]))


@pytest.mark.asyncio
async def test_measurement_rejects_calibration_from_another_station(monkeypatch):
    calibration = SimpleNamespace(
        id="calibration",
        status="approved",
        station_id="station-other",
        camera_id=None,
        lens_id="lens-a",
        checksum="d" * 64,
        geometry_json={"trusted": "server record"},
    )
    monkeypatch.setattr(
        eligibility.calibration_service,
        "get_approved_calibration_record",
        AsyncMock(return_value=calibration),
    )
    stages = [
        {
            "provider": "measurement",
            "calibration": {"calibration_version_id": "calibration"},
            "request": {"points": [[0, 0], [1, 1]], "roi": [0, 0, 10, 10]},
        }
    ]
    db = mock_db(approved_model(), calibration)
    with pytest.raises(HTTPException, match="station"):
        await validate_recipe_eligibility(db, recipe(stages=stages), station_id="station")


@pytest.mark.asyncio
async def test_measurement_rejects_calibration_from_another_camera(monkeypatch):
    calibration = SimpleNamespace(
        id="calibration",
        status="approved",
        station_id="station",
        camera_id="camera-other",
        lens_id="lens-a",
        checksum="d" * 64,
        geometry_json={"trusted": "server record"},
    )
    monkeypatch.setattr(
        eligibility.calibration_service,
        "get_approved_calibration_record",
        AsyncMock(return_value=calibration),
    )
    stages = [
        {
            "provider": "measurement",
            "calibration": {"calibration_version_id": "calibration"},
            "request": {"points": [[0, 0], [1, 1]], "roi": [0, 0, 10, 10]},
        }
    ]
    db = mock_db(approved_model(), calibration)
    with pytest.raises(HTTPException, match="camera"):
        await validate_recipe_eligibility(
            db, recipe(stages=stages), station_id="station", camera_id="camera-current"
        )


@pytest.mark.asyncio
async def test_measurement_rejects_client_lens_identity_that_differs_from_record(monkeypatch):
    calibration = SimpleNamespace(
        id="calibration",
        status="approved",
        station_id="station",
        camera_id="camera",
        lens_id="lens-approved",
        checksum="d" * 64,
        geometry_json={"trusted": "server record"},
    )
    monkeypatch.setattr(
        eligibility.calibration_service,
        "get_approved_calibration_record",
        AsyncMock(return_value=calibration),
    )
    stages = [
        {
            "provider": "measurement",
            "calibration": {
                "calibration_version_id": "calibration",
                "lens_id": "lens-client",
            },
            "request": {"points": [[0, 0], [1, 1]], "roi": [0, 0, 10, 10]},
        }
    ]
    db = mock_db(approved_model(), calibration)
    with pytest.raises(HTTPException, match="lens"):
        await validate_recipe_eligibility(
            db, recipe(stages=stages), station_id="station", camera_id="camera"
        )
