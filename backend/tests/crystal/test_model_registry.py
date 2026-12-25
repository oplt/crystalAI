"""Targeted tests for Crystal model registry: validation, lifecycle, and tenant isolation."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from backend.modules.crystal.model_registry import service
from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.model_registry.validation import (
    ArtifactValidationResult,
    validate_onnx_artifact_isolated,
    validate_upload_filename,
)


def test_validate_upload_filename_rejects_forbidden_extensions() -> None:
    with pytest.raises(ValueError, match="Forbidden"):
        validate_upload_filename("weights.pkl", "onnx")
    with pytest.raises(ValueError, match="Forbidden"):
        validate_upload_filename("checkpoint.pt", "onnx")
    with pytest.raises(ValueError, match="Unsupported model format"):
        validate_upload_filename("model.onnx", "pytorch")
    validate_upload_filename("detector.onnx", "onnx")
    with pytest.raises(ValueError, match="filename"):
        validate_upload_filename(f"{'a' * 256}.onnx", "onnx")


def test_isolated_validator_rejects_pickle_and_empty() -> None:
    empty_res = validate_onnx_artifact_isolated(b"")
    assert not empty_res.valid
    assert "empty" in (empty_res.error or "").lower()

    pickle_res = validate_onnx_artifact_isolated(b"\x80\x04\x95\x00\x00\x00\x00\x00")
    assert not pickle_res.valid
    assert "pickle" in (pickle_res.error or "").lower()


def test_isolated_validator_rejects_invalid_onnx_protobuf() -> None:
    res = validate_onnx_artifact_isolated(b"\x08\x07\x12\x04test\x00\x00\x00\x00")
    assert not res.valid
    assert "ONNX validation failed" in (res.error or "")


def test_inference_metadata_validation_and_mock_gate() -> None:
    from backend.modules.crystal.model_registry.schemas import parse_model_inference_metadata

    with pytest.raises(ValueError, match="mock"):
        parse_model_inference_metadata({"provider": "mock"})
    assert parse_model_inference_metadata(
        {"provider": "mock"}, allow_mock=True
    )["provider"] == "mock"
    with pytest.raises(ValueError):
        parse_model_inference_metadata({"normalized_boxes": "false"})


@pytest.mark.asyncio
async def test_tenant_isolation_blocks_unauthorized_project() -> None:
    db = AsyncMock()
    with patch(
        "backend.modules.crystal.model_registry.service.authorize_project",
        side_effect=HTTPException(status_code=403, detail="Forbidden"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await service.create_model(
                db,
                user_id="user-other",
                project_id="proj-secret",
                name="detector",
                task_type="object_detection",
                description=None,
            )
        assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_create_model_requires_editor_access() -> None:
    db = AsyncMock()
    model = SimpleNamespace(id="m1", project_id="p1")
    with (
        patch(
            "backend.modules.crystal.model_registry.service.authorize_project",
            new=AsyncMock(return_value=SimpleNamespace(id="p1", name="P1")),
        ) as authorize,
        patch(
            "backend.modules.crystal.model_registry.service.repository.create_model",
            new=AsyncMock(return_value=model),
        ),
    ):
        assert await service.create_model(
            db,
            user_id="u1",
            project_id="p1",
            name="detector",
            task_type="object_detection",
            description=None,
        ) is model

    authorize.assert_awaited_once_with(db, "u1", "p1", editor=True)


@pytest.mark.asyncio
async def test_model_version_lifecycle_validate_approve_archive() -> None:
    db = AsyncMock()
    now = datetime.now(UTC)
    model = CrystalModel(
        id="m1",
        project_id="p1",
        name="surface-detector",
        task_type="object_detection",
        description=None,
        created_by_id="u1",
        created_at=now,
        updated_at=now,
    )
    version = CrystalModelVersion(
        id="v1",
        model_id="m1",
        version="1.0.0",
        format="onnx",
        storage_key="crystal/models/p1/m1/1.0.0/test.onnx",
        checksum="abc",
        metadata_json={"input_width": 640, "input_height": 640},
        status="uploaded",
        validation_error=None,
        created_by_id="u1",
        created_at=now,
        updated_at=now,
    )
    version.model = model

    async def _fake_update(_db, entity, **kwargs):
        for k, v in kwargs.items():
            setattr(entity, k, v)
        return entity

    with (
        patch(
            "backend.modules.crystal.model_registry.service.authorize_project",
            new=AsyncMock(return_value=SimpleNamespace(id="p1", name="P1")),
        ) as authorize,
        patch(
            "backend.modules.crystal.model_registry.service.repository.get_version",
            new=AsyncMock(return_value=version),
        ),
        patch(
            "backend.modules.crystal.model_registry.service.repository.update_version_status",
            side_effect=_fake_update,
        ),
        patch(
            "backend.modules.crystal.model_registry.service._load_artifact",
            new=AsyncMock(return_value=b"synthetic-onnx"),
        ),
        patch(
            "backend.modules.crystal.model_registry.service.validate_onnx_artifact_isolated",
            return_value=ArtifactValidationResult(valid=True),
        ),
    ):
        validated = await service.validate_model_version(db, user_id="u1", version_id="v1")
        assert validated.status == "ready"

        approved = await service.approve_model_version(db, user_id="u1", version_id="v1")
        assert approved.status == "approved"
        assert approved.approved_by_id == "u1"

        archived = await service.archive_model_version(db, user_id="u1", version_id="v1")
        assert archived.status == "archived"

    assert authorize.await_count == 3
    assert all(
        call.args == (db, "u1", "p1") and call.kwargs == {"editor": True}
        for call in authorize.await_args_list
    )
