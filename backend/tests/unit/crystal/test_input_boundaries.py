import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_image_filename_length_is_bounded() -> None:
    from backend.modules.crystal.inspections.service import validate_image_upload

    with pytest.raises(ValueError, match="filename"):
        validate_image_upload(PNG_1X1, "image/png", f"{'a' * 256}.png")


def test_rule_labels_and_rule_counts_are_bounded() -> None:
    from backend.modules.crystal.inspections.schemas import (
        InspectionRuleSchema,
        RuntimeInferenceRequest,
    )

    with pytest.raises(ValueError):
        InspectionRuleSchema.model_validate(
            {"type": "object_presence", "label": "x" * 256}
        )

    request = {
        "inspection_id": "inspection-1",
        "project_id": "project-1",
        "model_version_id": "version-1",
        "model_version": "v1",
        "image_storage_key": "image-key",
        "image_checksum": "checksum",
        "image_content_type": "image/png",
        "model_storage_key": "model-key",
        "model_checksum": "checksum",
        "rules": [
            {"rule_type": "object_presence", "label": "cap"} for _ in range(21)
        ],
    }
    with pytest.raises(ValueError):
        RuntimeInferenceRequest.model_validate(request)


@pytest.mark.asyncio
async def test_model_version_rejects_path_traversal(monkeypatch) -> None:
    from backend.modules.crystal.model_registry import service

    model = SimpleNamespace(id="model-1", project_id="project-1")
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


@pytest.mark.asyncio
async def test_model_local_storage_rejects_traversal(monkeypatch, tmp_path) -> None:
    from backend.modules.crystal.model_registry import service

    root = tmp_path / "artifacts"
    monkeypatch.setattr(service, "_LOCAL_FALLBACK_DIR", root)
    monkeypatch.setattr(
        service,
        "ObjectStorage",
        lambda: SimpleNamespace(is_configured=False),
    )

    with pytest.raises(ValueError, match="storage key"):
        await service._store_artifact("../escape.bin", b"bad")

    assert not (tmp_path / "escape.bin").exists()


@pytest.mark.asyncio
async def test_configured_model_storage_rejects_traversal(monkeypatch) -> None:
    from backend.modules.crystal.model_registry import service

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
async def test_configured_inspection_storage_rejects_traversal(monkeypatch) -> None:
    from backend.modules.crystal.inspections import service

    download = AsyncMock(return_value=b"image")
    storage = SimpleNamespace(is_configured=True, download_bytes=download)

    with pytest.raises(ValueError, match="storage key"):
        await service._storage_get(storage, "../escape.png")

    download.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_artifact_size_is_bounded(monkeypatch) -> None:
    from backend.modules.crystal.model_registry import service

    model = SimpleNamespace(id="model-1", project_id="project-1")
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
    from sqlalchemy.exc import IntegrityError

    from backend.modules.crystal.model_registry import service

    model = SimpleNamespace(id="model-1", project_id="project-1")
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
async def test_history_includes_projects_beyond_first_hundred(monkeypatch) -> None:
    from backend.modules.crystal.inspections import service as inspection_service

    class HistoryRepo:
        def __init__(self) -> None:
            self.project_ids = None

        async def list_history(self, project_ids, *, limit, offset):
            self.project_ids = project_ids
            return [], 0

    first_page = [SimpleNamespace(id=f"project-{index}") for index in range(100)]
    second_page = [SimpleNamespace(id="project-100")]
    accessible = AsyncMock(
        side_effect=[(first_page, 101), (second_page, 101)]
    )
    monkeypatch.setattr(inspection_service, "accessible_projects", accessible)
    repo = HistoryRepo()
    service = inspection_service.InspectionService(AsyncMock(), repo=repo)

    await service.list_history(user_id="user-1")

    assert repo.project_ids == [f"project-{index}" for index in range(101)]
    assert accessible.await_count == 2
