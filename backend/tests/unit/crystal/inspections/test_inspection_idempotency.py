"""Inspection retries must identify the same validated request."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.inspections import service as inspections
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

PNG_A = b"\x89PNG\r\n\x1a\nimage-a"
PNG_B = b"\x89PNG\r\n\x1a\nimage-b"
REQUEST = {
    "user_id": "user-1",
    "model_version_id": "version-1",
    "filename": "image.png",
    "content": PNG_A,
    "content_type": "image/png",
    "rules": [],
    "station_id": None,
    "recipe_version_id": None,
    "deployment_id": None,
    "product_id": None,
    "batch_id": None,
    "industrial_sequence_id": None,
}


def _existing(*, legacy: bool = False) -> SimpleNamespace:
    validated, rules, fingerprint = inspections._validated_submission(**REQUEST)
    return SimpleNamespace(
        id="inspection-1",
        execution_status="COMPLETED",
        request_fingerprint=None if legacy else fingerprint,
        created_by_id=REQUEST["user_id"],
        model_version_id=REQUEST["model_version_id"],
        original_filename=REQUEST["filename"],
        image_checksum=validated.checksum,
        image_content_type=validated.content_type,
        rules_json=rules,
        station_id=None,
        recipe_version_id=None,
        deployment_id=None,
        product_id=None,
        batch_id=None,
        industrial_sequence_id=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_matching_retry_returns_existing_without_upload(monkeypatch, legacy: bool) -> None:
    monkeypatch.setattr(inspections, "authorize_crystal_operator", AsyncMock())
    existing = _existing(legacy=legacy)
    repo = SimpleNamespace(get_by_idempotency_key=AsyncMock(return_value=existing))
    storage = SimpleNamespace(put_bytes=AsyncMock())
    service = inspections.InspectionService(AsyncMock(), repo=repo, storage=storage)

    result, storage_key = await service.create_inspection_in_transaction(
        **REQUEST, idempotency_key="retry-key"
    )

    assert result is existing
    assert storage_key is None
    storage.put_bytes.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize(
    "changes",
    [
        {"content": PNG_B},
        {"model_version_id": "version-2"},
        {"rules": [{"rule_type": "object_count", "expected_count": 1}]},
        {"user_id": "user-2"},
    ],
)
async def test_changed_request_rejects_reused_key(monkeypatch, legacy: bool, changes: dict) -> None:
    monkeypatch.setattr(inspections, "authorize_crystal_operator", AsyncMock())
    repo = SimpleNamespace(get_by_idempotency_key=AsyncMock(return_value=_existing(legacy=legacy)))
    storage = SimpleNamespace(put_bytes=AsyncMock())
    service = inspections.InspectionService(AsyncMock(), repo=repo, storage=storage)

    with pytest.raises(HTTPException) as error:
        await service.create_inspection_in_transaction(
            **{**REQUEST, **changes}, idempotency_key="retry-key"
        )

    assert error.value.status_code == 409
    storage.put_bytes.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_request_persists_fingerprint(monkeypatch) -> None:
    monkeypatch.setattr(inspections, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(inspections, "validate_inspection_links", AsyncMock())
    entity = SimpleNamespace(id="inspection-1")
    repo = SimpleNamespace(
        get_by_idempotency_key=AsyncMock(return_value=None),
        create=AsyncMock(return_value=entity),
    )
    storage = SimpleNamespace(put_bytes=AsyncMock())
    version = SimpleNamespace(
        status="approved", metadata_json={}, storage_key="model", checksum="sum"
    )
    service = inspections.InspectionService(
        AsyncMock(), repo=repo, storage=storage, version_getter=AsyncMock(return_value=version)
    )

    result, storage_key = await service.create_inspection_in_transaction(
        **REQUEST, idempotency_key="retry-key"
    )

    assert result is entity
    assert storage_key is not None
    expected_fingerprint = inspections._validated_submission(**REQUEST)[2]
    assert repo.create.await_args.kwargs["request_fingerprint"] == expected_fingerprint


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [False, True])
async def test_unique_key_race_checks_committed_payload(changed: bool) -> None:
    existing = _existing()
    repo = SimpleNamespace(get_by_idempotency_key=AsyncMock(return_value=existing))
    db = AsyncMock()
    service = inspections.InspectionService(db, repo=repo, storage=SimpleNamespace())
    service.create_inspection_in_transaction = AsyncMock(
        side_effect=IntegrityError("INSERT", {}, Exception("duplicate"))
    )
    service.discard_uncommitted_upload = AsyncMock()
    request = {**REQUEST, "content": PNG_B if changed else PNG_A}

    if changed:
        with pytest.raises(HTTPException) as error:
            await service.create_inspection(**request, idempotency_key="retry-key")
        assert error.value.status_code == 409
    else:
        assert await service.create_inspection(**request, idempotency_key="retry-key") is existing
    db.rollback.assert_awaited_once()
