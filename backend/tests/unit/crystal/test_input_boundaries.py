import base64
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.inspections import service as inspection_service
from backend.modules.crystal.inspections.schemas import (
    InspectionRuleSchema,
    RuntimeInferenceRequest,
)
from backend.modules.crystal.inspections.service import validate_image_upload
from backend.modules.crystal.model_registry import service
from backend.modules.crystal.model_registry.schemas import CrystalModelCreate
from backend.modules.crystal.model_registry.validation import validate_upload_filename
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@pytest.mark.parametrize(
    "task_type", ["object_detection", "anomaly", "segmentation", "classification"]
)
def test_model_create_accepts_all_supported_task_types(task_type: str) -> None:
    model = CrystalModelCreate(name="Fixture model", task_type=task_type)

    assert model.task_type == task_type


@pytest.mark.parametrize("task_type", ["detection", "semantic_segmentation", "unknown"])
def test_model_create_rejects_noncanonical_task_types(task_type: str) -> None:
    with pytest.raises(ValueError):
        CrystalModelCreate(name="Fixture model", task_type=task_type)


@pytest.mark.asyncio
async def test_model_creation_service_rejects_unsupported_task_before_authorization(
    monkeypatch,
) -> None:
    authorize = AsyncMock()
    create_model = AsyncMock()
    monkeypatch.setattr(service, "authorize_crystal_operator", authorize)
    monkeypatch.setattr(service.repository, "create_model", create_model)

    with pytest.raises(HTTPException) as exc_info:
        await service.create_model(
            AsyncMock(),
            user_id="user-1",
            name="Unsupported",
            task_type="semantic_segmentation",
            description=None,
        )

    assert exc_info.value.status_code == 422
    authorize.assert_not_awaited()
    create_model.assert_not_awaited()


@pytest.mark.parametrize(("filename", "model_format"), [("model.onnx", "onnx"), ("model.pt", "pt")])
def test_model_upload_accepts_supported_artifact_format(filename: str, model_format: str) -> None:
    validate_upload_filename(filename, model_format)


@pytest.mark.parametrize(
    ("filename", "model_format"),
    [("model.pt", "onnx"), ("model.onnx", "pt"), ("model.pth", "pt"), ("model.pkl", "pt")],
)
def test_model_upload_rejects_mismatched_or_unsafe_artifact_format(
    filename: str, model_format: str
) -> None:
    with pytest.raises(ValueError):
        validate_upload_filename(filename, model_format)


def test_image_filename_length_is_bounded() -> None:
    with pytest.raises(ValueError, match="filename"):
        validate_image_upload(PNG_1X1, "image/png", f"{'a' * 256}.png")


def test_rule_labels_and_rule_counts_are_bounded() -> None:
    with pytest.raises(ValueError):
        InspectionRuleSchema.model_validate({"type": "object_presence", "label": "x" * 256})

    request = {
        "inspection_id": "inspection-1",
        "model_version_id": "version-1",
        "model_version": "v1",
        "image_storage_key": "image-key",
        "image_checksum": "checksum",
        "image_content_type": "image/png",
        "model_storage_key": "model-key",
        "model_checksum": "checksum",
        "rules": [{"rule_type": "object_presence", "label": "cap"} for _ in range(21)],
    }
    with pytest.raises(ValueError):
        RuntimeInferenceRequest.model_validate(request)


@pytest.mark.asyncio
async def test_model_version_rejects_path_traversal(monkeypatch) -> None:
    model = SimpleNamespace(id="model-1")
    monkeypatch.setattr(service, "get_model", AsyncMock(return_value=model))
    store = AsyncMock()
    monkeypatch.setattr(service, "_store_artifact", store)
    monkeypatch.setattr(
        service.repository,
        "create_version",
        AsyncMock(return_value=SimpleNamespace(id="version-1")),
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.upload_model_version(
            AsyncMock(),
            user_id="user-1",
            model_id=model.id,
            version="../escape",
            model_format="onnx",
            filename="model.onnx",
            content=b"model",
            metadata_json={},
        )

    assert exc_info.value.status_code == 400
    store.assert_not_awaited()


@pytest.mark.parametrize("task_type", ["object_detection", "classification"])
@pytest.mark.asyncio
async def test_pt_model_version_stages_checkpoint_for_async_onnx_conversion(
    monkeypatch, task_type: str
) -> None:
    model = SimpleNamespace(id="model-1", task_type=task_type)
    monkeypatch.setattr(service, "get_model", AsyncMock(return_value=model))
    store = AsyncMock()
    monkeypatch.setattr(service, "_store_artifact", store)
    create_version = AsyncMock(
        return_value=SimpleNamespace(
            id="version-1", status="converting", conversion_source_key="staged.pt"
        )
    )
    monkeypatch.setattr(service.repository, "create_version", create_version)
    db = SimpleNamespace(commit=AsyncMock())

    version = await service.upload_model_version(
        db,
        user_id="user-1",
        model_id=model.id,
        version="1.0.0",
        model_format="pt",
        filename="checkpoint.pt",
        content=b"checkpoint",
        metadata_json={},
    )

    assert version.status == "converting"
    assert store.await_args.args[0].endswith(".pt")
    assert store.await_args.args[1] == b"checkpoint"
    assert create_version.await_args.kwargs["model_format"] == "onnx"
    assert create_version.await_args.kwargs["status"] == "converting"
    assert create_version.await_args.kwargs["conversion_source_key"].endswith(".pt")
    assert db.commit.await_count == 1


@pytest.mark.parametrize("task_type", ["anomaly", "segmentation"])
@pytest.mark.asyncio
async def test_pt_model_version_rejects_tasks_without_yolo_conversion(
    monkeypatch, task_type: str
) -> None:
    model = SimpleNamespace(id="model-1", task_type=task_type)
    monkeypatch.setattr(service, "get_model", AsyncMock(return_value=model))
    store = AsyncMock()
    create_version = AsyncMock()
    monkeypatch.setattr(service, "_store_artifact", store)
    monkeypatch.setattr(service.repository, "create_version", create_version)

    with pytest.raises(HTTPException) as exc_info:
        await service.upload_model_version(
            AsyncMock(),
            user_id="user-1",
            model_id=model.id,
            version="1.0.0",
            model_format="pt",
            filename="checkpoint.pt",
            content=b"checkpoint",
            metadata_json={},
        )

    assert exc_info.value.status_code == 422
    store.assert_not_awaited()
    create_version.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_storage_rejects_traversal_before_s3_upload(monkeypatch) -> None:
    upload = AsyncMock()
    monkeypatch.setattr(
        service,
        "ObjectStorage",
        lambda: SimpleNamespace(upload_bytes=upload),
    )

    with pytest.raises(ValueError, match="storage key"):
        await service._store_artifact("../escape.bin", b"bad")

    upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_artifact_save_uses_s3_instead_of_local_fallback(monkeypatch) -> None:
    upload = AsyncMock()
    monkeypatch.setattr(
        service,
        "ObjectStorage",
        lambda: SimpleNamespace(is_configured=False, upload_bytes=upload),
    )

    await service._store_artifact("crystal/models/model.onnx", b"model")

    upload.assert_awaited_once_with(
        object_key="crystal/models/model.onnx",
        body=b"model",
        content_type="application/octet-stream",
        cache_control="private, max-age=3600",
    )


@pytest.mark.asyncio
async def test_configured_model_storage_rejects_traversal(monkeypatch) -> None:
    download = AsyncMock(return_value=b"artifact")
    monkeypatch.setattr(
        service,
        "ObjectStorage",
        lambda: SimpleNamespace(is_configured=True, download_bytes=download),
    )

    with pytest.raises(ValueError, match="storage key"):
        await service._load_artifact("../escape.bin")

    download.assert_not_awaited()


@pytest.mark.asyncio
async def test_configured_inspection_storage_rejects_traversal() -> None:
    download = AsyncMock(return_value=b"image")
    storage = SimpleNamespace(is_configured=True, download_bytes=download)

    with pytest.raises(ValueError, match="storage key"):
        await inspection_service._storage_get(storage, "../escape.png")

    download.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_artifact_size_is_bounded(monkeypatch) -> None:
    model = SimpleNamespace(id="model-1")
    monkeypatch.setattr(service, "get_model", AsyncMock(return_value=model))
    monkeypatch.setattr(service.settings, "STORAGE_MAX_OBJECT_BYTES", 8)
    monkeypatch.setattr(service, "_store_artifact", AsyncMock())
    monkeypatch.setattr(
        service.repository,
        "create_version",
        AsyncMock(return_value=SimpleNamespace(id="version-1")),
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.upload_model_version(
            AsyncMock(),
            user_id="user-1",
            model_id=model.id,
            version="1.0.0",
            model_format="onnx",
            filename="model.onnx",
            content=b"123456789",
            metadata_json={},
        )

    assert exc_info.value.status_code == 413


@pytest.mark.asyncio
async def test_model_failed_version_insert_cleans_up_artifact(monkeypatch) -> None:
    model = SimpleNamespace(id="model-1")
    monkeypatch.setattr(service, "get_model", AsyncMock(return_value=model))
    monkeypatch.setattr(service, "_store_artifact", AsyncMock())
    delete = AsyncMock()
    monkeypatch.setattr(service, "_delete_artifact", delete, raising=False)
    monkeypatch.setattr(
        service.repository,
        "create_version",
        AsyncMock(side_effect=IntegrityError("insert", {}, Exception("duplicate"))),
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.upload_model_version(
            AsyncMock(),
            user_id="user-1",
            model_id=model.id,
            version="1.0.0",
            model_format="onnx",
            filename="model.onnx",
            content=b"model",
            metadata_json={},
        )

    assert exc_info.value.status_code == 409
    delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_history_uses_explicit_crystal_membership(monkeypatch) -> None:
    authorize = AsyncMock()
    monkeypatch.setattr(inspection_service, "authorize_crystal_operator", authorize)
    repo = SimpleNamespace(list_history=AsyncMock(return_value=([], 0, False)))
    db = AsyncMock()
    service = inspection_service.InspectionService(db, repo=repo)

    items, total, next_cursor = await service.list_history(user_id="user-1", limit=37, offset=100)

    assert items == []
    assert total == 0
    assert next_cursor is None
    authorize.assert_awaited_once_with(db, "user-1")
    repo.list_history.assert_awaited_once_with(limit=37, offset=100)


@pytest.mark.asyncio
async def test_history_cursor_round_trip_and_rejection() -> None:
    cursor_time = datetime(2026, 12, 26, 12, 30, tzinfo=UTC)
    inspection = SimpleNamespace(id="insp-1", created_at=cursor_time)
    cursor = inspection_service.encode_history_cursor(inspection)
    decoded_time, decoded_id = inspection_service.decode_history_cursor(cursor)
    assert decoded_time == cursor_time
    assert decoded_id == "insp-1"
    with pytest.raises(HTTPException) as err:
        inspection_service.decode_history_cursor("not-a-valid-cursor")
    assert err.value.status_code == 422
