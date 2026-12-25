"""Targeted tests for Crystal inspections, idempotency, and failure handling."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from backend.modules.crystal.inspections import service
from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    ExecutionStatus,
    InspectionDecision,
)
from backend.modules.crystal.inspections.schemas import (
    InspectionRuleSchema,
    RuntimeInferenceResponse,
)


@pytest.mark.asyncio
async def test_create_inspection_requires_approved_model() -> None:
    db = AsyncMock()
    version = SimpleNamespace(id="v1", status="ready", model=SimpleNamespace(project_id="p1"))
    with (
        patch(
            "backend.modules.crystal.inspections.service.authorize_project",
            new=AsyncMock(return_value=SimpleNamespace(id="p1")),
        ),
        patch(
            "backend.modules.crystal.inspections.service.get_version",
            new=AsyncMock(return_value=version),
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await service.create_inspection(
                db,
                user_id="u1",
                project_id="p1",
                model_version_id="v1",
                filename="sample.png",
                content=b"png-bytes",
                rules=[InspectionRuleSchema(rule_type="object_presence", label="cap")],
            )
        assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_persist_runtime_result_is_idempotent_and_handles_error() -> None:
    db = AsyncMock()
    inspection = CrystalInspection(
        id="insp-1",
        project_id="p1",
        model_version_id="v1",
        image_storage_key="k",
        image_checksum="c",
        rules_json=[],
        execution_status=ExecutionStatus.RUNNING.value,
        created_by_id="u1",
        created_at=datetime.now(UTC),
    )

    async def _fake_update(_db, entity, **kwargs):
        for k, v in kwargs.items():
            if v is not None:
                setattr(entity, k, v)
        return entity

    inspection.error_code = "STALE_ERROR"
    with patch(
        "backend.modules.crystal.inspections.service.repository.update_inspection_result",
        side_effect=_fake_update,
    ):
        failed = await service.mark_inspection_failed(db, inspection, "Runtime timeout")
        assert failed.execution_status == ExecutionStatus.FAILED.value
        assert failed.decision == InspectionDecision.ERROR.value
        assert failed.error_code is None

        # Now complete it and verify subsequent calls are idempotent
        inspection.execution_status = ExecutionStatus.RUNNING.value
        inspection.error_code = "RUNTIME_TIMEOUT"
        completed = await service.persist_runtime_result(
            db,
            inspection,
            RuntimeInferenceResponse(
                inspection_id="insp-1",
                decision="PASS",
                detections=[],
                rule_outcomes=[],
                inference_ms=12.5,
                total_ms=15.0,
            ),
        )
        assert completed.execution_status == ExecutionStatus.COMPLETED.value
        assert completed.decision == InspectionDecision.PASS.value
        assert completed.error_code is None
        assert completed.error_message is None

        # Subsequent call should not overwrite COMPLETED
        again = await service.mark_inspection_failed(db, completed, "Should be ignored")
        assert again.execution_status == ExecutionStatus.COMPLETED.value
        assert again.decision == InspectionDecision.PASS.value


@pytest.mark.asyncio
async def test_late_runtime_result_cannot_overwrite_failed_inspection() -> None:
    db = AsyncMock()
    inspection = CrystalInspection(
        id="insp-1",
        project_id="p1",
        model_version_id="v1",
        image_storage_key="k",
        image_checksum="c",
        rules_json=[],
        execution_status=ExecutionStatus.FAILED.value,
        decision=InspectionDecision.ERROR.value,
        created_by_id="u1",
        created_at=datetime.now(UTC),
    )
    update = AsyncMock()
    with patch(
        "backend.modules.crystal.inspections.service.repository.update_inspection_result",
        new=update,
    ):
        result = await service.persist_runtime_result(
            db,
            inspection,
            RuntimeInferenceResponse(
                inspection_id="insp-1",
                decision="PASS",
                detections=[],
                rule_outcomes=[],
            ),
        )

    assert result.execution_status == ExecutionStatus.FAILED.value
    assert result.decision == InspectionDecision.ERROR.value
    update.assert_not_awaited()


@pytest.mark.asyncio
async def test_error_runtime_response_persists_error_result() -> None:
    from backend.modules.crystal.inspections.repository import InspectionRepository

    db = AsyncMock()
    inspection = CrystalInspection(
        id="insp-1",
        project_id="p1",
        model_version_id="v1",
        image_storage_key="k",
        image_checksum="c",
        rules_json=[],
        execution_status=ExecutionStatus.RUNNING.value,
        created_by_id="u1",
        created_at=datetime.now(UTC),
    )

    async def _fake_update(_db, entity, **kwargs):
        for key, value in kwargs.items():
            if value is not None:
                setattr(entity, key, value)
        return entity

    save = AsyncMock()
    with (
        patch(
            "backend.modules.crystal.inspections.service.repository.update_inspection_result",
            side_effect=_fake_update,
        ),
        patch.object(InspectionRepository, "save_result", new=save),
    ):
        await service.persist_runtime_result(
            db,
            inspection,
            RuntimeInferenceResponse(
                inspection_id="insp-1",
                decision="ERROR",
                rule_outcomes=[],
                error_message="runtime failed",
            ),
        )

    assert save.await_args.kwargs["decision"] == InspectionDecision.ERROR.value
    assert inspection.execution_status == ExecutionStatus.FAILED.value
    assert inspection.decision == InspectionDecision.ERROR.value
