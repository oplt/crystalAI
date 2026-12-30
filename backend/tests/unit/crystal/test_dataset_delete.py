"""Dataset deletion transaction, authorization and storage-cleanup regressions."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from backend.modules.crystal.datasets import service
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError


def _result(rows):
    return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


def _db(*rows):
    return SimpleNamespace(
        execute=AsyncMock(side_effect=[_result(row) for row in rows]),
        delete=AsyncMock(),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )


def test_dataset_storage_keys_collects_valid_owned_keys_without_duplicates():
    items = [
        SimpleNamespace(
            storage_key="crystal/datasets/dataset-1/item.png",
            annotations_json=[
                {"mask": {"storage_key": "crystal/datasets/imports/job/0-mask.png"}},
                {"mask": {"storage_key": "crystal/datasets/dataset-2/other.png"}},
                {"mask": {"storage_key": "../escape.png"}},
                {"mask": "not-an-object"},
            ],
        ),
        SimpleNamespace(
            storage_key="crystal/datasets/dataset-1/item.png",
            annotations_json=None,
        ),
        SimpleNamespace(
            storage_key="crystal/datasets/dataset-1/../escape.png",
            annotations_json=[],
        ),
    ]
    versions = [
        SimpleNamespace(
            manifest_json={
                "items": [
                    {
                        "storage_key": "crystal/datasets/dataset-1/item.png",
                        "annotations": [
                            {"mask": {"storage_key": "crystal/datasets/imports/job/0-mask.png"}}
                        ],
                    },
                    {"storage_key": "crystal/datasets/dataset-2/other.png"},
                    {"storage_key": "/absolute.png"},
                    "not-an-object",
                ]
            }
        ),
        SimpleNamespace(manifest_json={"items": "not-a-list"}),
        SimpleNamespace(manifest_json=[]),
    ]

    assert service._dataset_storage_keys("dataset-1", items, versions) == {
        "crystal/datasets/dataset-1/item.png",
        "crystal/datasets/imports/job/0-mask.png",
    }


@pytest.mark.asyncio
async def test_delete_dataset_commits_audit_then_cleans_storage(monkeypatch):
    events = []
    dataset = SimpleNamespace(id="dataset-1")
    item = SimpleNamespace(
        storage_key="crystal/datasets/dataset-1/item.png",
        annotations_json=[],
    )
    version = SimpleNamespace(
        manifest_json={
            "items": [
                {
                    "storage_key": "crystal/datasets/dataset-1/item.png",
                    "annotations": [
                        {"mask": {"storage_key": "crystal/datasets/imports/job/0-mask.png"}}
                    ],
                }
            ]
        }
    )
    db = _db([item], [version])
    db.commit.side_effect = lambda: events.append("commit")
    audit_log = AsyncMock()
    storage = SimpleNamespace(delete_object=AsyncMock(side_effect=events.append))
    authorize = AsyncMock()
    monkeypatch.setattr(service, "authorize_crystal_operator", authorize)
    monkeypatch.setattr(service, "workspace_get", AsyncMock(return_value=dataset))
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=audit_log))
    monkeypatch.setattr(service, "ObjectStorage", lambda: storage)

    await service.delete_dataset(db, user_id="editor", dataset_id="dataset-1")

    authorize.assert_awaited_once_with(db, "editor", editor=True)
    db.delete.assert_awaited_once_with(dataset)
    audit_log.assert_awaited_once_with(
        "crystal.dataset.deleted",
        user_id="editor",
        resource_type="crystal_dataset",
        resource_id="dataset-1",
    )
    db.commit.assert_awaited_once()
    assert storage.delete_object.await_args_list == [
        call("crystal/datasets/dataset-1/item.png"),
        call("crystal/datasets/imports/job/0-mask.png"),
    ]
    assert events == [
        "commit",
        "crystal/datasets/dataset-1/item.png",
        "crystal/datasets/imports/job/0-mask.png",
    ]
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_dataset_requires_editor(monkeypatch):
    db = Mock()
    workspace_get = AsyncMock()
    monkeypatch.setattr(
        service,
        "authorize_crystal_operator",
        AsyncMock(side_effect=HTTPException(status_code=403, detail="Editor role required")),
    )
    monkeypatch.setattr(service, "workspace_get", workspace_get)

    with pytest.raises(HTTPException) as error:
        await service.delete_dataset(db, user_id="viewer", dataset_id="dataset-1")

    assert error.value.status_code == 403
    workspace_get.assert_not_awaited()
    db.delete.assert_not_called()


@pytest.mark.asyncio
async def test_delete_dataset_missing_returns_404(monkeypatch):
    db = _db()
    storage = SimpleNamespace(delete_object=AsyncMock())
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "workspace_get", AsyncMock(return_value=None))
    monkeypatch.setattr(service, "ObjectStorage", lambda: storage)

    with pytest.raises(HTTPException) as error:
        await service.delete_dataset(db, user_id="editor", dataset_id="dataset-1")

    assert error.value.status_code == 404
    db.execute.assert_not_awaited()
    db.delete.assert_not_awaited()
    storage.delete_object.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_dataset_referenced_by_training_job_rolls_back_without_cleanup(
    monkeypatch,
):
    dataset = SimpleNamespace(id="dataset-1")
    item = SimpleNamespace(
        storage_key="crystal/datasets/dataset-1/item.png",
        annotations_json=[],
    )
    db = _db([item], [])
    db.commit.side_effect = IntegrityError("DELETE", {}, Exception("foreign key"))
    audit_log = AsyncMock()
    storage = SimpleNamespace(delete_object=AsyncMock())
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "workspace_get", AsyncMock(return_value=dataset))
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=audit_log))
    monkeypatch.setattr(service, "ObjectStorage", lambda: storage)

    with pytest.raises(HTTPException) as error:
        await service.delete_dataset(db, user_id="editor", dataset_id="dataset-1")

    assert error.value.status_code == 409
    assert "referenced by training jobs" in error.value.detail
    db.rollback.assert_awaited_once()
    db.commit.assert_awaited_once()
    storage.delete_object.assert_not_awaited()
