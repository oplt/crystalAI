"""Unit tests for bounded inspection evidence streaming."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.storage import ObjectStorage, ObjectStorageError, ObjectTooLargeError
from backend.modules.crystal.inspections import service
from fastapi import HTTPException


def _inspection(storage_key: str, *, deleted_at: datetime | None = None):
    return SimpleNamespace(
        id="insp-1",
        image_storage_key=storage_key,
        image_content_type="image/png",
        evidence_deleted_at=deleted_at,
    )


async def _collect(stream) -> list[bytes]:
    return [chunk async for chunk in stream]


@pytest.mark.asyncio
async def test_stream_evidence_reads_s3_in_bounded_chunks(monkeypatch):
    payload = b"x" * 150_000

    async def get_object(_key, *, chunk_size, max_bytes):
        assert max_bytes == service.settings.STORAGE_MAX_OBJECT_BYTES

        async def chunks():
            for offset in range(0, len(payload), chunk_size):
                yield payload[offset : offset + chunk_size]

        return len(payload), chunks()

    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    insp = _inspection("evidence.png")
    repo = SimpleNamespace(get_by_id=AsyncMock(return_value=insp))
    storage = SimpleNamespace(get_object_size_and_stream=AsyncMock(side_effect=get_object))
    svc = service.InspectionService(db=object(), storage=storage)
    svc.repo = repo

    returned_insp, content_length, stream = await svc.stream_evidence(
        user_id="user-1", inspection_id="insp-1"
    )
    chunks = await _collect(stream)

    assert returned_insp is insp
    assert content_length == len(payload)
    assert len(chunks) == 3
    assert max(len(chunk) for chunk in chunks) <= 64 * 1024
    assert b"".join(chunks) == payload
    storage.get_object_size_and_stream.assert_awaited_once()


@pytest.mark.asyncio
async def test_stream_evidence_rejects_expired_and_missing_objects(monkeypatch):
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    storage = SimpleNamespace(
        get_object_size_and_stream=AsyncMock(side_effect=ObjectStorageError("missing"))
    )
    svc = service.InspectionService(db=object(), storage=storage)

    expired = _inspection("evidence.png", deleted_at=datetime.now(UTC))
    svc.repo = SimpleNamespace(get_by_id=AsyncMock(return_value=expired))
    with pytest.raises(HTTPException) as expired_err:
        await svc.stream_evidence(user_id="user-1", inspection_id="insp-1")
    assert expired_err.value.status_code == 404
    storage.get_object_size_and_stream.assert_not_awaited()

    missing = _inspection("missing.png")
    svc.repo = SimpleNamespace(get_by_id=AsyncMock(return_value=missing))
    with pytest.raises(ObjectStorageError, match="missing"):
        await svc.stream_evidence(user_id="user-1", inspection_id="insp-1")


@pytest.mark.asyncio
async def test_stream_evidence_rejects_oversized_s3_object(monkeypatch):
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service.settings, "STORAGE_MAX_OBJECT_BYTES", 512)
    insp = _inspection("huge.png")
    storage = SimpleNamespace(
        get_object_size_and_stream=AsyncMock(side_effect=ObjectTooLargeError("too large"))
    )
    svc = service.InspectionService(db=object(), storage=storage)
    svc.repo = SimpleNamespace(get_by_id=AsyncMock(return_value=insp))

    with pytest.raises(HTTPException) as err:
        await svc.stream_evidence(user_id="user-1", inspection_id="insp-1")
    assert err.value.status_code == 413


@pytest.mark.asyncio
async def test_object_storage_stream_rejects_oversized_and_closes_body(monkeypatch):
    class _FakeBody:
        def __init__(self, data: bytes) -> None:
            self._data = data
            self._offset = 0
            self.closed = False

        def read(self, size: int) -> bytes:
            chunk = self._data[self._offset : self._offset + size]
            self._offset += len(chunk)
            return chunk

        def close(self) -> None:
            self.closed = True

    storage = ObjectStorage()
    monkeypatch.setattr(ObjectStorage, "is_configured", property(lambda _self: True))

    oversized_body = _FakeBody(b"x" * 100)
    monkeypatch.setattr(
        storage,
        "_client",
        SimpleNamespace(
            get_object=lambda **_kwargs: {"ContentLength": 100, "Body": oversized_body}
        ),
    )
    with pytest.raises(ObjectTooLargeError):
        await storage.get_object_size_and_stream("k", chunk_size=16, max_bytes=64)
    assert oversized_body.closed is True

    valid_body = _FakeBody(b"a" * 40)
    storage._client = SimpleNamespace(
        get_object=lambda **_kwargs: {"ContentLength": 40, "Body": valid_body}
    )
    size, stream = await storage.get_object_size_and_stream("k", chunk_size=16, max_bytes=64)
    chunks = await _collect(stream)
    assert size == 40
    assert b"".join(chunks) == b"a" * 40
    assert len(chunks) == 3
    assert valid_body.closed is True
