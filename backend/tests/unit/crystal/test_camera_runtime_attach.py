"""Runtime registration may attach only to a matching camera owned by the caller."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.cameras import service as camera_service
from backend.modules.crystal.cameras.service import CameraService
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_runtime_registration_attaches_and_rotates_token(monkeypatch):
    camera = SimpleNamespace(
        id="camera-1",
        created_by_id="user-1",
        station_id="station-1",
        name="Test",
        source_type="mp4",
        source_config_json={"path": "/data/test.mp4"},
        status="offline",
        token_hash=None,
        token_created_at=None,
        updated_at=None,
    )
    db = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = camera
    service = CameraService(db, repo=repo)
    service._station_for_project = AsyncMock()
    monkeypatch.setattr(camera_service, "authorize_crystal_operator", AsyncMock())
    audit = SimpleNamespace(log=AsyncMock())
    monkeypatch.setattr(camera_service, "AuditRepository", lambda _db: audit)

    attached, token = await service.register_runtime(
        user_id="user-1",
        station_id="station-1",
        camera_id="camera-1",
        name="Test",
        source_type="mp4",
        source_config={"path": "/data/test.mp4"},
    )

    assert attached is camera
    assert token
    assert camera.token_hash == camera_service.hash_runtime_token(token)
    assert camera.token_hash != token
    assert audit.log.await_args.kwargs["metadata"]["attached"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "Different"},
        {"station_id": "other-station"},
        {"source_type": "usb", "source_config": {"device": 0}},
        {"source_config": {"path": "/different.mp4"}},
    ],
)
async def test_runtime_registration_rejects_configuration_mismatch(monkeypatch, overrides):
    camera = SimpleNamespace(
        id="camera-1",
        created_by_id="user-1",
        station_id="station-1",
        name="Test",
        source_type="mp4",
        source_config_json={"path": "/data/test.mp4"},
        status="offline",
    )
    db = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = camera
    service = CameraService(db, repo=repo)
    service._station_for_project = AsyncMock()
    monkeypatch.setattr(camera_service, "authorize_crystal_operator", AsyncMock())
    payload = {
        "user_id": "user-1",
        "station_id": "station-1",
        "camera_id": "camera-1",
        "name": "Test",
        "source_type": "mp4",
        "source_config": {"path": "/data/test.mp4"},
        **overrides,
    }

    with pytest.raises(HTTPException) as error:
        await service.register_runtime(**payload)

    assert error.value.status_code == 409
    assert not hasattr(camera, "token_hash")


@pytest.mark.asyncio
@pytest.mark.parametrize("state,code", [("missing", 404), ("other-owner", 404), ("inactive", 409)])
async def test_runtime_registration_preserves_access_and_inactive_boundaries(
    monkeypatch, state, code
):
    camera = SimpleNamespace(
        created_by_id="other-user" if state == "other-owner" else "user-1",
        status="inactive" if state == "inactive" else "offline",
    )
    db = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = None if state == "missing" else camera
    service = CameraService(db, repo=repo)
    service._station_for_project = AsyncMock()
    monkeypatch.setattr(camera_service, "authorize_crystal_operator", AsyncMock())

    with pytest.raises(HTTPException) as error:
        await service.register_runtime(
            user_id="user-1",
            station_id="station-1",
            camera_id="camera-1",
            name="Test",
            source_type="mp4",
            source_config={"path": "/data/test.mp4"},
        )

    assert error.value.status_code == code
    assert not hasattr(camera, "token_hash")
    db.commit.assert_not_awaited()
