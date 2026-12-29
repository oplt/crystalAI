"""Camera configuration boundaries and nonblocking local preview writes."""

import threading
from pathlib import Path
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
async def test_local_camera_preview_write_runs_outside_api_thread(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_LOCAL_PREVIEW_FALLBACK_DIR", tmp_path)
    original = Path.write_bytes
    threads = []

    def write(path, content):
        threads.append(threading.get_ident())
        return original(path, content)

    monkeypatch.setattr(Path, "write_bytes", write)
    await service._storage_put(
        SimpleNamespace(is_configured=False), "preview.jpg", b"jpeg", content_type="image/jpeg"
    )
    assert threads and threads[0] != threading.get_ident()


@pytest.mark.asyncio
async def test_retention_uses_storage_delete_that_reports_failure():

    strong = AsyncMock(side_effect=RuntimeError("storage unavailable"))
    weak = AsyncMock()
    storage = SimpleNamespace(delete_object_or_raise=strong, delete_object=weak)
    with pytest.raises(RuntimeError, match="storage unavailable"):
        await inspections._storage_delete(storage, "evidence.jpg")
    strong.assert_awaited_once()
    weak.assert_not_awaited()
