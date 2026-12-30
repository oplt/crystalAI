"""Model-version lifecycle recovery regressions."""

import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.storage import ObjectStorageError
from backend.modules.crystal.model_registry import service
from backend.modules.crystal.model_registry.validation import ArtifactValidationResult
from fastapi import HTTPException


def _entity(*, status: str, updated_at: datetime):
    artifact = b"fixture-model"
    return SimpleNamespace(
        id="version-1",
        status=status,
        validation_error=None,
        storage_key="artifact",
        checksum=hashlib.sha256(artifact).hexdigest(),
        metadata_json={},
        updated_at=updated_at,
    ), artifact


def _install_validation(monkeypatch, entity, artifact):
    async def update_status(_db, current, **values):
        for key, value in values.items():
            setattr(current, key, value)
        return current

    monkeypatch.setattr(service, "_get_authorized_version", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "_update_version_status", update_status)
    monkeypatch.setattr(service, "_load_artifact", AsyncMock(return_value=artifact))
    monkeypatch.setattr(
        service,
        "validate_onnx_artifact_isolated",
        lambda *_args, **_kwargs: ArtifactValidationResult(valid=True),
    )
    monkeypatch.setattr(
        service, "settings", SimpleNamespace(CRYSTAL_MODEL_VALIDATION_LEASE_SECONDS=60)
    )


@pytest.mark.asyncio
async def test_stale_validating_version_can_be_revalidated(monkeypatch) -> None:
    entity, artifact = _entity(
        status="validating", updated_at=datetime.now(UTC) - timedelta(seconds=120)
    )
    _install_validation(monkeypatch, entity, artifact)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    updated = await service.validate_model_version(db, user_id="user", version_id=entity.id)

    assert updated.status == "ready"
    assert service._load_artifact.await_count == 1


@pytest.mark.asyncio
async def test_active_validation_is_not_replaced(monkeypatch) -> None:
    entity, artifact = _entity(status="validating", updated_at=datetime.now(UTC))
    _install_validation(monkeypatch, entity, artifact)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    with pytest.raises(HTTPException) as error:
        await service.validate_model_version(db, user_id="user", version_id=entity.id)

    assert error.value.status_code == 409
    service._load_artifact.assert_not_awaited()


@pytest.mark.asyncio
async def test_artifact_read_uses_s3(monkeypatch):
    download = AsyncMock(return_value=b"model")
    monkeypatch.setattr(service, "ObjectStorage", lambda: SimpleNamespace(download_bytes=download))

    assert await service._load_artifact("model.onnx") == b"model"
    download.assert_awaited_once_with("model.onnx")


@pytest.mark.asyncio
async def test_missing_s3_artifact_propagates_storage_error(monkeypatch):
    download = AsyncMock(side_effect=ObjectStorageError("missing"))
    monkeypatch.setattr(service, "ObjectStorage", lambda: SimpleNamespace(download_bytes=download))

    with pytest.raises(ObjectStorageError, match="missing"):
        await service._load_artifact("missing.onnx")


@pytest.mark.asyncio
async def test_upload_metadata_uses_registered_task_and_discovered_signature(monkeypatch):
    signature = {
        "input_name": "image",
        "output_name": "scores",
        "input_shape": [1, 3, 32, 32],
        "output_shape": [1, 2],
        "num_classes": 2,
    }
    monkeypatch.setattr(
        service,
        "validate_onnx_artifact_isolated",
        lambda *_args, **kwargs: ArtifactValidationResult(
            valid=True, details={"metadata": {**kwargs["metadata"], "signature": signature}}
        ),
    )
    metadata = await service._prepare_upload_metadata(b"model", {}, task="classification")
    assert metadata["task"] == "classification"
    assert metadata["signature"]["num_classes"] == 2


@pytest.mark.asyncio
async def test_upload_rejects_mismatched_registered_task():
    with pytest.raises(HTTPException, match="registered model task"):
        await service._prepare_upload_metadata(
            b"model", {"task": "object_detection"}, task="anomaly"
        )


@pytest.mark.asyncio
async def test_validation_repairs_legacy_metadata_using_registry_task(monkeypatch):
    entity, artifact = _entity(status="uploaded", updated_at=datetime.now(UTC))
    entity.model = SimpleNamespace(task_type="anomaly")
    _install_validation(monkeypatch, entity, artifact)
    prepare = AsyncMock(return_value={"task": "anomaly", "signature": {"output_shape": [1, 1]}})
    monkeypatch.setattr(service, "_prepare_upload_metadata", prepare)
    updated = await service.validate_model_version(
        SimpleNamespace(commit=AsyncMock()), user_id="user", version_id=entity.id
    )
    prepare.assert_awaited_once_with(artifact, {}, task="anomaly")
    assert updated.status == "ready"
    assert updated.metadata_json["task"] == "anomaly"


@pytest.mark.asyncio
async def test_checkpoint_conversion_persists_only_validated_onnx(monkeypatch):
    checkpoint = b"trusted-yolo-checkpoint"
    converted = b"converted-onnx"
    entity = SimpleNamespace(
        id="version-1",
        model_id="model-1",
        version="1.0.0",
        status="converting",
        storage_key="placeholder.onnx",
        conversion_source_key="staged.pt",
        checksum=hashlib.sha256(checkpoint).hexdigest(),
        metadata_json={"task": "object_detection"},
        model=SimpleNamespace(task_type="object_detection"),
    )
    monkeypatch.setattr(service.repository, "get_version", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "_load_artifact", AsyncMock(return_value=checkpoint))
    monkeypatch.setattr(service, "convert_yolo_checkpoint", lambda *_args, **_kwargs: converted)
    monkeypatch.setattr(
        service,
        "_prepare_upload_metadata",
        AsyncMock(return_value={"task": "object_detection"}),
    )
    monkeypatch.setattr(
        service,
        "validate_onnx_artifact_isolated",
        lambda *_args, **_kwargs: ArtifactValidationResult(valid=True),
    )
    store = AsyncMock()
    delete = AsyncMock()
    monkeypatch.setattr(service, "_store_artifact", store)
    monkeypatch.setattr(service, "_delete_artifact", delete)
    finish = AsyncMock(return_value=entity)
    monkeypatch.setattr(service.repository, "finish_conversion", finish)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    await service.convert_model_version(db, version_id=entity.id)

    assert store.await_args.args[0].endswith(".onnx")
    assert store.await_args.args[1] == converted
    assert finish.await_args.kwargs["status"] == "uploaded"
    assert finish.await_args.kwargs["checksum"] == hashlib.sha256(converted).hexdigest()
    assert finish.await_args.kwargs["storage_key"] == store.await_args.args[0]
    delete.assert_awaited_once_with("staged.pt")
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_checkpoint_conversion_failure_is_visible_and_cleans_staging(monkeypatch):
    checkpoint = b"invalid-yolo-checkpoint"
    entity = SimpleNamespace(
        id="version-1",
        model_id="model-1",
        version="1.0.0",
        status="converting",
        storage_key="placeholder.onnx",
        conversion_source_key="staged.pt",
        checksum=hashlib.sha256(checkpoint).hexdigest(),
        metadata_json={"task": "object_detection"},
        model=SimpleNamespace(task_type="object_detection"),
    )
    monkeypatch.setattr(service.repository, "get_version", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "_load_artifact", AsyncMock(return_value=checkpoint))

    def fail_conversion(*_args, **_kwargs):
        raise RuntimeError("invalid checkpoint")

    monkeypatch.setattr(
        service,
        "convert_yolo_checkpoint",
        fail_conversion,
    )
    finish = AsyncMock(side_effect=lambda _db, **kwargs: _finish(entity, **kwargs))
    monkeypatch.setattr(service.repository, "finish_conversion", finish)
    store = AsyncMock()
    delete = AsyncMock()
    monkeypatch.setattr(service, "_store_artifact", store)
    monkeypatch.setattr(service, "_delete_artifact", delete)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    await service.convert_model_version(db, version_id=entity.id)

    assert entity.status == "conversion_failed"
    assert entity.validation_error
    store.assert_not_awaited()
    delete.assert_awaited_once_with("staged.pt")
    db.commit.assert_awaited_once()


def _finish(entity, **kwargs):
    for key, value in kwargs.items():
        setattr(entity, key, value)
    return entity
