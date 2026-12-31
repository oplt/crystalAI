"""Model-version lifecycle recovery regressions."""

import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from backend.core.storage import ObjectStorageError
from backend.modules.crystal.model_registry import router as model_registry_router
from backend.modules.crystal.model_registry import service
from backend.modules.crystal.model_registry.validation import ArtifactValidationResult
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError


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


def test_model_detail_response_includes_task_versions_in_bulk_list_shape() -> None:
    now = datetime.now(UTC)
    version = SimpleNamespace(
        id="version-1",
        model_id="model-1",
        version="1.0.0",
        format="onnx",
        storage_key="artifact",
        checksum="a" * 64,
        metadata_json={"task": "classification"},
        provenance_json={},
        status="uploaded",
        validation_error=None,
        created_by_id="user",
        approved_by_id=None,
        approved_at=None,
        created_at=now,
        updated_at=now,
    )
    model = SimpleNamespace(
        id="model-1",
        name="Classifier",
        task_type="classification",
        description=None,
        license_json={},
        created_by_id="user",
        created_at=now,
        updated_at=now,
        versions=[version],
    )

    response = model_registry_router._model_detail_response(model)

    assert response.task_type == "classification"
    assert len(response.versions) == 1
    assert response.versions[0].metadata_json["task"] == "classification"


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
        checkpoint_metadata_json={},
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
    # Source checkpoint is retained (not deleted) — it becomes the trainable checkpoint.
    delete.assert_not_awaited()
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
        checkpoint_metadata_json={},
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


@pytest.mark.asyncio
async def test_delete_model_version_commits_then_cleans_storage(monkeypatch) -> None:
    events = []
    entity = SimpleNamespace(
        id="version-1",
        storage_key="crystal/models/model/artifact.onnx",
        conversion_source_key="crystal/models/model/source.pt",
        checkpoint_storage_key="crystal/models/model/checkpoints/source.pt",
    )
    db = SimpleNamespace(
        commit=AsyncMock(side_effect=lambda: events.append("commit")),
        rollback=AsyncMock(),
    )
    delete_version = AsyncMock()
    audit_log = AsyncMock()
    monkeypatch.setattr(service, "_get_authorized_version", AsyncMock(return_value=entity))
    monkeypatch.setattr(service.repository, "delete_version", delete_version)
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=audit_log))
    delete_artifact = AsyncMock(side_effect=events.append)
    monkeypatch.setattr(service, "_delete_artifact", delete_artifact)

    await service.delete_model_version(db, user_id="editor", version_id="version-1")

    delete_version.assert_awaited_once_with(db, entity)
    audit_log.assert_awaited_once_with(
        "crystal.model_version.deleted",
        user_id="editor",
        resource_type="crystal_model_version",
        resource_id="version-1",
    )
    db.commit.assert_awaited_once()
    assert delete_artifact.await_args_list == [
        call("crystal/models/model/artifact.onnx"),
        call("crystal/models/model/source.pt"),
        call("crystal/models/model/checkpoints/source.pt"),
    ]
    assert events == [
        "commit",
        "crystal/models/model/artifact.onnx",
        "crystal/models/model/source.pt",
        "crystal/models/model/checkpoints/source.pt",
    ]
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_model_version_referenced_by_recipe_rolls_back_without_cleanup(
    monkeypatch,
) -> None:
    entity = SimpleNamespace(
        id="version-1",
        storage_key="crystal/models/model/artifact.onnx",
        conversion_source_key=None,
        checkpoint_storage_key=None,
    )
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    monkeypatch.setattr(service, "_get_authorized_version", AsyncMock(return_value=entity))
    monkeypatch.setattr(
        service.repository,
        "delete_version",
        AsyncMock(side_effect=IntegrityError("DELETE", {}, Exception("foreign key"))),
    )
    delete_artifact = AsyncMock()
    monkeypatch.setattr(service, "_delete_artifact", delete_artifact)

    with pytest.raises(HTTPException) as error:
        await service.delete_model_version(db, user_id="editor", version_id="version-1")

    assert error.value.status_code == 409
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()
    delete_artifact.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_model_version_requires_editor_and_existing_version(monkeypatch) -> None:
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    monkeypatch.setattr(
        service,
        "authorize_crystal_operator",
        AsyncMock(side_effect=HTTPException(status_code=403, detail="Editor role required")),
    )
    get_version = AsyncMock()
    monkeypatch.setattr(service.repository, "get_version", get_version)

    with pytest.raises(HTTPException) as denied:
        await service.delete_model_version(db, user_id="viewer", version_id="version-1")
    assert denied.value.status_code == 403
    get_version.assert_not_awaited()

    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service.repository, "get_version", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as missing:
        await service.delete_model_version(db, user_id="editor", version_id="version-1")
    assert missing.value.status_code == 404


@pytest.mark.asyncio
async def test_delete_model_commits_before_cleaning_artifacts(monkeypatch) -> None:
    events = []
    version = SimpleNamespace(
        storage_key="crystal/models/model/artifact.onnx",
        conversion_source_key="crystal/models/model/source.pt",
        checkpoint_storage_key="crystal/models/model/checkpoints/source.pt",
    )
    model = SimpleNamespace(id="model-1", versions=[version])
    db = SimpleNamespace(
        commit=AsyncMock(side_effect=lambda: events.append("commit")),
        rollback=AsyncMock(),
    )
    delete_model = AsyncMock()
    audit_log = AsyncMock()
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service.repository, "get_model", AsyncMock(return_value=model))
    monkeypatch.setattr(service.repository, "delete_model", delete_model)
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=audit_log))
    delete_artifact = AsyncMock(side_effect=events.append)
    monkeypatch.setattr(service, "_delete_artifact", delete_artifact)

    await service.delete_model(db, user_id="editor", model_id="model-1")

    delete_model.assert_awaited_once_with(db, model)
    audit_log.assert_awaited_once_with(
        "crystal.model.deleted",
        user_id="editor",
        resource_type="crystal_model",
        resource_id="model-1",
    )
    assert events == [
        "commit",
        "crystal/models/model/artifact.onnx",
        "crystal/models/model/source.pt",
        "crystal/models/model/checkpoints/source.pt",
    ]
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_model_referenced_by_recipe_rolls_back_without_cleanup(
    monkeypatch,
) -> None:
    events = []
    version = SimpleNamespace(
        storage_key="crystal/models/model/artifact.onnx",
        conversion_source_key=None,
        checkpoint_storage_key=None,
    )
    model = SimpleNamespace(id="model-1", versions=[version])
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service.repository, "get_model", AsyncMock(return_value=model))
    monkeypatch.setattr(
        service.repository,
        "delete_model",
        AsyncMock(side_effect=IntegrityError("DELETE", {}, Exception("foreign key"))),
    )
    delete_artifact = AsyncMock(side_effect=events.append)
    monkeypatch.setattr(service, "_delete_artifact", delete_artifact)

    with pytest.raises(HTTPException) as error:
        await service.delete_model(db, user_id="editor", model_id="model-1")

    assert error.value.status_code == 409
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()
    assert events == []
