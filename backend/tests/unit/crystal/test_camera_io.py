"""Camera configuration boundaries and S3 preview writes."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.cameras import service
from backend.modules.crystal.inspections import service as inspections
from fastapi import HTTPException


@pytest.mark.parametrize(
    "url,code",
    [
        ("rtsp://192.168.1.10/live", 501),
        ("rtsp://rebinding.local/live", 501),
        ("rtsp://8.8.8.8/live", 422),
        ("rtsp://user:password@192.168.1.10/live", 422),
    ],
)
def test_rtsp_configuration_does_not_claim_enforced_connectivity(url, code, monkeypatch):
    monkeypatch.setattr(service.settings, "CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS", [])
    monkeypatch.setattr(service.settings, "CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS", [])
    monkeypatch.setattr(service.settings, "CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY", None)
    with pytest.raises(HTTPException) as error:
        service._camera_source_config("rtsp", {"url": url})
    assert error.value.status_code == code


@pytest.mark.asyncio
async def test_camera_preview_write_uses_s3():
    upload = AsyncMock()
    storage = SimpleNamespace(upload_bytes=upload)

    await service._storage_put(storage, "preview.jpg", b"jpeg", content_type="image/jpeg")

    upload.assert_awaited_once_with(
        object_key="preview.jpg",
        body=b"jpeg",
        content_type="image/jpeg",
        cache_control="private, max-age=300",
    )


@pytest.mark.asyncio
async def test_retention_uses_storage_delete_that_reports_failure():

    strong = AsyncMock(side_effect=RuntimeError("storage unavailable"))
    weak = AsyncMock()
    storage = SimpleNamespace(delete_object_or_raise=strong, delete_object=weak)
    with pytest.raises(RuntimeError, match="storage unavailable"):
        await inspections._storage_delete(storage, "evidence.jpg")
    strong.assert_awaited_once()
    weak.assert_not_awaited()
