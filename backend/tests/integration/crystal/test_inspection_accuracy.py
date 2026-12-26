"""Real PostgreSQL persistence and real standalone ONNX runtime regressions."""

import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from backend.core.db.dependencies import get_db
from backend.modules.crystal.dependencies import get_crystal_principal
from backend.modules.crystal.inspections import router as inspection_router
from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    CrystalInspectionResult,
    ExecutionStatus,
)
from backend.modules.crystal.inspections.repository import InspectionRepository
from backend.modules.crystal.inspections.runtime import (
    RuntimeContractError,
    RuntimeInferenceResponse,
    SubprocessRuntimeClient,
)
from backend.modules.crystal.inspections.schemas import StageLineageError
from backend.modules.crystal.inspections.service import InspectionService
from backend.modules.crystal.model_registry import service as models
from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.models import CrystalWorkspaceMember
from backend.modules.identity.models import User
from backend.modules.identity.public import Principal
from fastapi import FastAPI, HTTPException
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[4]
FIXTURES = ROOT / "tests/fixtures/crystal/onnx_v1"
COMMAND = str(ROOT / "services/crystal-runtime/.venv/bin/crystal-runtime")


def _measurement_stage(calibration: dict, value: float, method: str) -> dict:
    calibration_id = calibration["calibration_version_id"]
    calibration_checksum = calibration["calibration_checksum"]
    return {
        "provider": "measurement",
        "model_version_id": "version",
        "model_version": "fixture-v1",
        "model_checksum": None,
        "calibration_version_id": calibration_id,
        "calibration_checksum": calibration_checksum,
        "detections": [
            {
                "class_id": 0,
                "class_name": "measurement",
                "confidence": 1.0,
                "bbox": [0.0, 0.0, 10.0, 10.0],
                "measurements": {
                    method: value,
                    f"{method}_uncertainty": 0.1,
                    f"{method}_coverage_probability": 0.95,
                },
            }
        ],
        "measurements": [
            {
                "method": method,
                "value": value,
                "unit": "mm",
                "uncertainty": 0.1,
                "coverage_probability": 0.95,
                "points_px": [[0.0, 0.0], [10.0, 0.0]],
                "roi": [0.0, 0.0, 10.0, 10.0],
                "calibration_version_id": calibration_id,
                "calibration_version": calibration["version"],
                "calibration_checksum": calibration_checksum,
                "station_id": "station-1",
            }
        ],
    }


@pytest_asyncio.fixture
async def database():
    url = os.environ.get("CRYSTAL_ACCURACY_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set CRYSTAL_ACCURACY_TEST_DATABASE_URL to disposable PostgreSQL")
    schema = f"accuracy_{uuid4().hex}"
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    metadata = MetaData()
    for model in (
        User,
        CrystalWorkspaceMember,
        CrystalModel,
        CrystalModelVersion,
        CrystalInspection,
        CrystalInspectionResult,
    ):
        model.__table__.to_metadata(metadata)
    async with engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.run_sync(metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        fixture_value = "fixture-only"
        db.add(User(id="user", email="user@example.test", password_hash=fixture_value))
        await db.flush()
        db.add(CrystalWorkspaceMember(user_id="user", role="owner"))
        await db.commit()
    try:
        yield sessions
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await engine.dispose()


async def seed(
    sessions,
    artifact="rgb_probe.onnx",
    image=None,
    status="approved",
    max_attempts=3,
    training_provenance=None,
):
    model = (FIXTURES / artifact).read_bytes() if artifact != "corrupt" else b"not an ONNX file"
    image = (FIXTURES / "input.png").read_bytes() if image is None else image
    checksum = hashlib.sha256(model).hexdigest()
    metadata = {"provider": "onnx", "output_format": "nms_free", "class_names": ["dent", "scratch"]}
    async with sessions() as db:
        db.add(CrystalModel(id="model", name="fixture-only", created_by_id="user"))
        await db.flush()
        db.add(
            CrystalModelVersion(
                id="version",
                model_id="model",
                version="fixture-v1",
                storage_key="artifact",
                checksum=checksum,
                metadata_json=metadata,
                provenance_json=training_provenance or {},
                status=status,
                created_by_id="user",
            )
        )
        db.add(
            CrystalInspection(
                id="inspection",
                model_version_id="version",
                image_storage_key="image",
                image_checksum=hashlib.sha256(image).hexdigest(),
                image_content_type="image/png",
                model_storage_key="artifact",
                model_checksum=checksum,
                runtime_metadata_json=metadata,
                rules_json=[
                    {"rule_type": "max_defects", "max_count": 0, "decision_on_fail": "FAIL"}
                ],
                created_by_id="user",
                max_attempts=max_attempts,
            )
        )
        await db.commit()
    return SimpleNamespace(
        get_bytes=AsyncMock(side_effect=lambda key: {"image": image, "artifact": model}[key])
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("artifact,expected", [("rgb_probe.onnx", "FAIL"), ("empty.onnx", "PASS")])
@pytest.mark.parametrize("with_training_provenance", [False, True])
async def test_real_model_lifecycle_and_reference_decision(
    database, monkeypatch, artifact, expected, with_training_provenance
):
    provenance = (
        {
            "job_id": "training-job",
            "provider": "local",
            "dataset_version_checksum": "a" * 64,
            "seed": 42,
            "dependency_versions": {"ultralytics": "8.0"},
            "held_out_evaluation": {
                "map50": 0.8,
                "map50_95": 0.7,
                "precision": 0.85,
                "recall": 0.75,
            },
        }
        if with_training_provenance
        else None
    )
    storage = await seed(
        database, artifact=artifact, status="uploaded", training_provenance=provenance
    )
    monkeypatch.setattr(
        models, "_load_artifact", AsyncMock(return_value=(FIXTURES / artifact).read_bytes())
    )
    async with database() as db:
        validated = await models.validate_model_version(db, user_id="user", version_id="version")
        assert validated.status == "ready"
        approved = await models.approve_model_version(db, user_id="user", version_id="version")
        assert approved.status == "approved"
        outcome = await InspectionService(
            db, storage=storage, runtime_client=SubprocessRuntimeClient(COMMAND)
        ).execute_inspection("inspection")
        assert outcome.inspection.execution_status == ExecutionStatus.COMPLETED
        assert outcome.inspection.decision == expected
        app = FastAPI()
        app.include_router(inspection_router.router, prefix="/api/v1/crystal")
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_crystal_principal] = lambda: Principal(
            id="user",
            email="user@example.test",
            full_name="User",
            is_active=True,
            is_verified=True,
            is_admin=False,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            api_result = await client.get("/api/v1/crystal/inspections/inspection/result")
        assert api_result.status_code == 200
        assert api_result.json()["decision"] == expected
    async with database() as db:
        row = await db.get(CrystalInspection, "inspection")
        result = await db.get(CrystalInspectionResult, "inspection")
        assert result.decision == expected
        assert row.model_version_id == "version" and row.model_checksum
        if artifact == "rgb_probe.onnx":
            assert result.detections_json[0]["bbox"] == pytest.approx([2, 1, 6, 3])
            assert result.detections_json[0]["confidence"] == pytest.approx(0.9)
        else:
            assert result.detections_json == []


@pytest.mark.asyncio
async def test_advanced_result_persists_explicit_stage_lineage(database):
    await seed(database)
    calibrations = [
        {
            "calibration_version_id": "calibration-v3",
            "calibration_checksum": "calibration-checksum",
            "version": "3",
        },
        {
            "calibration_version_id": "calibration-v4",
            "calibration_checksum": "calibration-checksum-4",
            "version": "4",
        },
    ]
    stage_results = [
        _measurement_stage(calibrations[0], 1.0, "edge_length"),
        _measurement_stage(calibrations[1], 2.0, "point_distance"),
    ]
    # The primary model checksum is server-owned and is filled from the persisted
    # inspection when the admitted manifest is built.
    async with database() as db:
        inspection = await db.get(CrystalInspection, "inspection")
        for stage in stage_results:
            stage["model_checksum"] = inspection.model_checksum
        manifest = {
            "contract_version": "1.0",
            "recipe_version_id": "recipe-1",
            "recipe_checksum": "recipe-checksum",
            "model_id": "model",
            "model_version": "fixture-v1",
            "model_version_id": "version",
            "model_checksum": inspection.model_checksum,
            "attempt_generation": inspection.attempt_count,
            "transforms": [],
            "stages": [
                {
                    "provider": "measurement",
                    "calibration": calibration,
                    "request": {"name": "edge" if index == 0 else "width"},
                }
                for index, calibration in enumerate(calibrations)
            ],
        }
        result = await InspectionRepository(db).save_result(
            inspection=inspection,
            decision="PASS",
            detections_json=[],
            rule_results_json=[],
            stage_results_json=stage_results,
            lineage_json={},
            stage_manifest=manifest,
        )
        await db.commit()
        assert result is not None
        assert result.model_version_id == "version"
        assert result.model_checksum == inspection.model_checksum
        assert result.calibration_version_id is None
        assert result.calibration_checksum is None
        assert len(result.calibrations_json) == 2

    async with database() as db:
        stored = await db.get(CrystalInspectionResult, "inspection")
        assert len(stored.stage_results_json) == 2
        assert len(stored.lineage_json["stages"]) == 2
        assert stored.lineage_json["recipe_checksum"] == "recipe-checksum"
        assert [item["calibration_version_id"] for item in stored.calibrations_json] == [
            "calibration-v3",
            "calibration-v4",
        ]


@pytest.mark.asyncio
async def test_invalid_stage_lineage_never_persists_pass(database):
    await seed(database)
    async with database() as db:
        inspection = await db.get(CrystalInspection, "inspection")
        manifest = {
            "contract_version": "1.0",
            "recipe_version_id": "recipe-1",
            "recipe_checksum": "recipe-checksum",
            "model_version": "fixture-v1",
            "model_version_id": "version",
            "model_checksum": inspection.model_checksum,
            "attempt_generation": inspection.attempt_count,
            "transforms": [],
            "stages": [
                {
                    "provider": "measurement",
                    "calibration": {
                        "calibration_version_id": "calibration-v3",
                        "calibration_checksum": "c" * 64,
                    },
                    "request": {"name": "edge"},
                }
            ],
        }
        with pytest.raises(StageLineageError, match="calibration lineage"):
            await InspectionRepository(db).save_result(
                inspection=inspection,
                decision="PASS",
                detections_json=[],
                rule_results_json=[],
                stage_results_json=[
                    {
                        **_measurement_stage(
                            {
                                "calibration_version_id": "calibration-v3",
                                "calibration_checksum": "d" * 64,
                                "version": "3",
                            },
                            1.0,
                            "edge_length",
                        ),
                        "model_checksum": inspection.model_checksum,
                    }
                ],
                lineage_json={},
                stage_manifest=manifest,
            )
        await db.rollback()

    async with database() as db:
        inspection = await db.get(CrystalInspection, "inspection")
        result = await db.get(CrystalInspectionResult, "inspection")
        assert result is None
        assert inspection.decision is None


@pytest.mark.asyncio
async def test_stale_validating_version_recovers_through_real_repository(database, monkeypatch):
    await seed(database, status="validating")
    async with database() as db:
        version = await db.get(CrystalModelVersion, "version")
        version.updated_at = datetime.now(UTC) - timedelta(seconds=120)
        await db.commit()
    monkeypatch.setattr(
        models,
        "_load_artifact",
        AsyncMock(return_value=(FIXTURES / "rgb_probe.onnx").read_bytes()),
    )

    async with database() as db:
        validated = await models.validate_model_version(db, user_id="user", version_id="version")

    assert validated.status == "ready"
    assert validated.validation_error is None


@pytest.mark.asyncio
@pytest.mark.parametrize("artifact,image", [("corrupt", None), ("rgb_probe.onnx", b"not an image")])
async def test_corrupt_input_is_error_not_fail_or_pass(database, artifact, image):
    storage = await seed(database, artifact=artifact, image=image)
    async with database() as db:
        outcome = await InspectionService(
            db, storage=storage, runtime_client=SubprocessRuntimeClient(COMMAND)
        ).execute_inspection("inspection")
        assert outcome.inspection.execution_status == ExecutionStatus.FAILED
        assert outcome.inspection.decision == "ERROR"
        assert outcome.inspection.attempt_count == 1
        assert outcome.retry_delay_seconds is None


@pytest.mark.asyncio
async def test_artifact_lineage_change_fails_before_runtime(database):
    storage = await seed(database)
    async with database() as other:
        (await other.get(CrystalModelVersion, "version")).checksum = "changed"
        await other.commit()
    runtime = SimpleNamespace(infer=AsyncMock())
    async with database() as db:
        outcome = await InspectionService(
            db, storage=storage, runtime_client=runtime
        ).execute_inspection("inspection")
        assert outcome.inspection.error_code == "MODEL_LINEAGE_MISMATCH"
        assert outcome.inspection.decision == "ERROR"
        runtime.infer.assert_not_awaited()


@pytest.mark.asyncio
async def test_retries_survive_real_rollback_expiration_and_exhaust(database):
    storage = await seed(database, max_attempts=2)
    runtime = SimpleNamespace(
        infer=AsyncMock(
            side_effect=RuntimeContractError(
                "RUNTIME_TIMEOUT", "Runtime timed out.", retryable=True
            )
        )
    )
    async with database() as db:
        service = InspectionService(db, storage=storage, runtime_client=runtime)
        first = await service.execute_inspection("inspection")
        assert first.inspection.execution_status == ExecutionStatus.QUEUED
        assert first.inspection.decision is None and first.retry_delay_seconds == 1
        second = await service.execute_inspection("inspection")
        assert second.inspection.execution_status == ExecutionStatus.FAILED
        assert second.inspection.decision == "ERROR" and second.inspection.attempt_count == 2
        assert second.retry_delay_seconds is None


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["model_version", "error_message", "exception"])
async def test_inconsistent_response_or_exception_never_yields_pass(database, failure):
    storage = await seed(database)

    async def infer(request, **_kwargs):
        if failure == "exception":
            raise RuntimeError("credential=test-secret-not-for-storage")
        return RuntimeInferenceResponse(
            inspection_id=request.inspection_id,
            model_version_id=request.model_version_id,
            model_version="wrong" if failure == "model_version" else request.model_version,
            model_id=request.model_version_id,
            detections=[],
            inference_latency_ms=1,
            runtime_latency_ms=1,
            rule_evaluation={
                "decision": "PASS",
                "results": [{"rule_type": "max_defects", "passed": True}],
            },
            error_message="Execution failed" if failure == "error_message" else None,
        )

    async with database() as db:
        outcome = await InspectionService(
            db, storage=storage, runtime_client=SimpleNamespace(infer=infer)
        ).execute_inspection("inspection")
        assert outcome.inspection.decision == "ERROR"
        assert outcome.inspection.execution_status == ExecutionStatus.FAILED
        assert "test-secret" not in outcome.inspection.error_message
        assert await db.get(CrystalInspectionResult, "inspection") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("raises", [False, True])
async def test_stale_worker_cannot_overwrite_new_attempt(database, raises):
    storage = await seed(database)
    entered, release = asyncio.Event(), asyncio.Event()

    async def infer(request, **kwargs):
        entered.set()
        await release.wait()
        if raises:
            raise RuntimeContractError("RUNTIME_TIMEOUT", "Old attempt failed.", retryable=True)
        return await SubprocessRuntimeClient(COMMAND).infer(request, **kwargs)

    async with database() as db:
        service = InspectionService(
            db, storage=storage, runtime_client=SimpleNamespace(infer=infer)
        )
        task = asyncio.create_task(service.execute_inspection("inspection"))
        await asyncio.wait_for(entered.wait(), 5)
        async with database() as other:
            row = await other.get(CrystalInspection, "inspection")
            row.attempt_count = 2
            await other.commit()
        release.set()
        outcome = await asyncio.wait_for(task, 10)
        assert outcome.result is None
    async with database() as db:
        row = await db.get(CrystalInspection, "inspection")
        assert row.execution_status == ExecutionStatus.RUNNING and row.attempt_count == 2
        assert row.decision is None
        assert await db.get(CrystalInspectionResult, "inspection") is None


@pytest.mark.asyncio
async def test_concurrent_model_transitions_reject_stale_state(database):
    await seed(database, status="ready")
    async with database() as stale, database() as other:
        await stale.get(CrystalModelVersion, "version")
        # Hold a strong reference so the stale identity-map entry is retained.
        cached = await models.repository.get_version(stale, "version")
        await models.archive_model_version(other, user_id="user", version_id="version")
        with pytest.raises(HTTPException) as error:
            await models.approve_model_version(stale, user_id="user", version_id=cached.id)
        assert error.value.status_code == 409
    async with database() as db:
        assert (await db.get(CrystalModelVersion, "version")).status == "archived"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["corrupt", "checksum", "unavailable"])
async def test_failed_validation_rejects_artifact_and_blocks_approval(
    database, monkeypatch, failure
):
    artifact = "corrupt" if failure == "corrupt" else "rgb_probe.onnx"
    await seed(database, artifact=artifact, status="uploaded")
    loader = (
        AsyncMock(side_effect=OSError("secret filesystem details"))
        if failure == "unavailable"
        else AsyncMock(return_value=b"not an ONNX file" if failure == "corrupt" else b"changed")
    )
    monkeypatch.setattr(models, "_load_artifact", loader)
    async with database() as db:
        result = await models.validate_model_version(db, user_id="user", version_id="version")
        assert result.status == "rejected"
        assert "secret" not in result.validation_error
        with pytest.raises(HTTPException) as error:
            await models.approve_model_version(db, user_id="user", version_id="version")
        assert error.value.status_code == 409
