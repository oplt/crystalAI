"""Derive connection state without changing the configured camera lifecycle."""

from datetime import UTC, datetime, timedelta

from backend.core.config import settings
from backend.modules.crystal.cameras.models import CameraStatus


def camera_connection_state(status: str, heartbeat: datetime | None) -> tuple[str, bool]:
    stale = heartbeat is None
    if heartbeat is not None:
        heartbeat = heartbeat.replace(tzinfo=UTC) if heartbeat.tzinfo is None else heartbeat
        stale = heartbeat < datetime.now(UTC) - timedelta(
            seconds=settings.CRYSTAL_CAMERA_HEALTH_STALE_SECONDS
        )
    if status == CameraStatus.INACTIVE.value:
        return status, stale
    return (CameraStatus.OFFLINE.value if stale else status), stale
