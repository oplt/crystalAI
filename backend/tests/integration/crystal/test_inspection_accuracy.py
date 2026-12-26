"""Real PostgreSQL persistence and real standalone ONNX runtime regressions."""

import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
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
from backend.modules.crystal.inspections.service import InspectionService
from backend.modules.crystal.model_registry import service as models
from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.models import CrystalWorkspaceMember
from backend.modules.identity.models import User
from fastapi import HTTPException
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[4]
FIXTURES = ROOT / "tests/fixtures/crystal/onnx_v1"
COMMAND = str(ROOT / "services/crystal-runtime/.venv/bin/crystal-runtime")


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


async def seed(sessions, artifact="rgb_probe.onnx", image=None, status="approved", max_attempts=3):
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
async def test_real_model_lifecycle_and_reference_decision(
    database, monkeypatch, artifact, expected
):
    storage = await seed(database, artifact=artifact, status="uploaded")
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
    stage_results = [
        {
            "provider": "measurement",
            "model_version_id": "measurement-model-v2",
            "model_version": "v2",
            "model_checksum": "measurement-model-checksum",
            "calibration_version_id": "calibration-v3",
            "calibration_checksum": "calibration-checksum",
        }
    ]
    async with database() as db:
        inspection = await db.get(CrystalInspection, "inspection")
        result = await InspectionRepository(db).save_result(
            inspection=inspection,
            decision="PASS",
            detections_json=[],
            rule_results_json=[],
            stage_results_json=stage_results,
            lineage_json={"stages": stage_results},
        )
        await db.commit()
        assert result is not None
        assert result.model_version_id == "version"
        assert result.model_checksum == inspection.model_checksum
        assert result.calibration_version_id == "calibration-v3"
        assert result.calibration_checksum == "calibration-checksum"

    async with database() as db:
        stored = await db.get(CrystalInspectionResult, "inspection")
        assert stored.stage_results_json == stage_results
        assert stored.lineage_json == {"stages": stage_results}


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
