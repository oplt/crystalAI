"""Camera lists and health must agree about missing or expired heartbeats."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.crystal.cameras.health import camera_connection_state
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.cameras.schemas import CameraResponse
from backend.modules.crystal.cameras.service import CameraService


@pytest.mark.parametrize("source_type", ["rtsp", "mp4", "usb"])
@pytest.mark.parametrize("heartbeat_kind", ["missing", "expired", "fresh"])
@pytest.mark.asyncio
async def test_list_response_and_health_agree(source_type, heartbeat_kind):
    now = datetime.now(UTC)
    heartbeat = {
        "missing": None,
        "expired": now - timedelta(seconds=settings.CRYSTAL_CAMERA_HEALTH_STALE_SECONDS + 1),
        "fresh": now,
    }[heartbeat_kind]
    camera = CrystalCamera(
        id="camera-1",
        station_id="station-1",
        name="Test",
        source_type=source_type,
        source_config_json={},
        status="active",
        last_heartbeat_at=heartbeat,
        health_json={"status": "running"},
        created_at=now,
        updated_at=now,
    )
    service = CameraService(AsyncMock())
    service.repo = AsyncMock()
    service.repo.get_latest_event.return_value = None
    response = CameraResponse.model_validate(camera)
    health = await service.get_health(camera)
    assert (
        response.status == health.status == ("active" if heartbeat_kind == "fresh" else "offline")
    )
    assert camera.status == "active"


def test_parked_camera_remains_inactive():
    assert camera_connection_state("inactive", None) == ("inactive", True)


def test_naive_database_timestamp_is_utc():
    assert camera_connection_state("active", datetime.now(UTC).replace(tzinfo=None)) == (
        "active",
        False,
    )
