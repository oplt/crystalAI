"""Native archive boundaries and managed-image/mask persistence regressions."""

import hashlib
import io
import json
import stat
import zipfile
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.crystal.datasets import export_service, import_service
from backend.modules.crystal.datasets.import_archive import extract_archive
from backend.modules.crystal.datasets.importers.contracts import (
    DatasetImportResult,
    ImportConversionReport,
    ImportedItem,
    split_items_by_group,
)
from fastapi import HTTPException
from PIL import Image


def item(name, *, provenance="derived", split="train", holdout=False):
    return ImportedItem(
        name,
        name,
        name,
        1,
        "anomaly",
        "anomaly_mask",
        "group",
        split,
        provenance,
        [],
        held_out_benchmark=holdout,
    )


def test_held_out_group_appearing_last_never_leaks_and_order_does_not_matter():
    items = [item("first"), item("last", split="test", holdout=True)]
    first = split_items_by_group(items)
    second = split_items_by_group(list(reversed(items)))
    assert {entry.filename: entry.split for entry in first} == {
        entry.filename: entry.split for entry in second
    }
    assert all(entry.split == "test" for entry in first)
    assert first[0].split_provenance == "inherited_source_group"


def test_conflicting_official_group_splits_fail():
    with pytest.raises(ValueError, match="conflict"):
        split_items_by_group(
            [
                item("train", provenance="source_official"),
                item("test", provenance="source_official", split="test"),
            ]
        )


@pytest.mark.parametrize(
    "name,mode", [("../escape", 0), ("/escape", 0), ("link", stat.S_IFLNK << 16)]
)
def test_unsafe_archive_members_are_rejected(tmp_path, name, mode):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo(name)
        info.external_attr = mode
        archive.writestr(info, b"outside")
    with pytest.raises(ValueError):
        extract_archive(buffer.getvalue(), tmp_path, max_bytes=1024)


def png(value, size=(4, 4)):
    buffer = io.BytesIO()
    Image.new("RGB", size, (value, 30, 60)).save(buffer, format="PNG")
    return buffer.getvalue()


def anomaly_archive(*, invalid_mask=False):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for index in range(8):
            archive.writestr(f"train/good/{index}.png", png(index))
        archive.writestr("test/scratch/defect.png", png(100))
        archive.writestr(
            "ground_truth/scratch/defect_mask.png", png(255, (2, 2) if invalid_mask else (4, 4))
        )
    return buffer.getvalue()


class _MemoryObjectStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def upload_bytes(self, *, object_key, body, content_type, cache_control=None):
        assert content_type
        assert cache_control == "private, max-age=3600"
        self.objects[object_key] = body

    async def download_bytes(self, object_key):
        return self.objects[object_key]

    async def delete_object(self, object_key):
        self.objects.pop(object_key, None)


def _install_memory_storage(monkeypatch) -> _MemoryObjectStorage:
    storage = _MemoryObjectStorage()
    for module in (import_service.service, import_service, export_service):
        monkeypatch.setattr(module, "ObjectStorage", lambda: storage)
    return storage


@pytest.mark.asyncio
async def test_import_persists_mask_after_temporary_upload_cleanup_and_exports(monkeypatch):
    monkeypatch.setattr(import_service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(import_service.service, "get_dataset", AsyncMock())
    storage = _install_memory_storage(monkeypatch)
    db = Mock(flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock(), rollback=AsyncMock())
    entity = await import_service.import_version(
        db,
        user_id="user",
        dataset_id="dataset",
        version="v1",
        source_format="mvtec",
        content=anomaly_archive(),
        license_metadata={"license": "fixture"},
    )
    manifest = entity.manifest_json
    assert manifest["license_metadata"] == {"license": "fixture"}
    held_out = next(entry for entry in manifest["items"] if entry["split"] == "test")
    mask = held_out["annotations"][0]["mask"]
    assert hashlib.sha256(storage.objects[mask["storage_key"]]).hexdigest() == mask["checksum"]
    assert held_out["storage_key"] in storage.objects
    entity.status = "published"
    monkeypatch.setattr(export_service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(export_service, "workspace_get", AsyncMock(return_value=entity))
    exported = await export_service.export_version(db, user_id="user", version_id="v1")
    with zipfile.ZipFile(io.BytesIO(exported)) as archive:
        assert json.loads(archive.read("manifest.json"))["task_type"] == "anomaly"
        assert any(name.startswith("masks/") for name in archive.namelist())
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_invalid_mask_rolls_back_and_removes_staged_storage(monkeypatch):
    monkeypatch.setattr(import_service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(import_service.service, "get_dataset", AsyncMock())
    storage = _install_memory_storage(monkeypatch)
    db = Mock(rollback=AsyncMock(), commit=AsyncMock())
    with pytest.raises(HTTPException) as error:
        await import_service.import_version(
            db,
            user_id="user",
            dataset_id="dataset",
            version="v1",
            source_format="mvtec",
            content=anomaly_archive(invalid_mask=True),
            license_metadata={},
        )
    assert error.value.status_code == 422
    assert not storage.objects
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_import_authorization_precedes_archive_processing(monkeypatch):
    monkeypatch.setattr(
        import_service,
        "authorize_crystal_operator",
        AsyncMock(side_effect=HTTPException(status_code=403, detail="Editor role required")),
    )
    parse = Mock()
    monkeypatch.setattr(import_service, "parse_archive", parse)
    with pytest.raises(HTTPException) as error:
        await import_service.import_version(
            Mock(),
            user_id="viewer",
            dataset_id="dataset",
            version="v1",
            source_format="mvtec",
            content=b"not a ZIP",
            license_metadata={},
        )
    assert error.value.status_code == 403
    parse.assert_not_called()


def test_manifest_rejects_duplicate_content_and_conflicting_group_splits():
    report = ImportConversionReport("fixture", "fixture", "anomaly", "anomaly_mask", 2, {}, [], [])
    first = item("first", split="train")
    second = item("second", split="test")
    result = DatasetImportResult(
        "anomaly", "anomaly_mask", [{"id": 0, "name": "good"}], [first, second], {}, {}, report
    )
    with pytest.raises(ValueError, match="group"):
        result.to_manifest()
    second = replace(second, sequence_key="another", checksum=first.checksum)
    with pytest.raises(ValueError, match="content"):
        replace(result, items=[first, second]).to_manifest()
