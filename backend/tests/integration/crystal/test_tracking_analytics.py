"""Disposable PostgreSQL persistence coverage for single-camera zone analytics."""

from datetime import UTC, datetime, timedelta

import pytest
from backend.modules.crystal.analytics.models import CrystalTrackingEvent
from backend.modules.crystal.analytics.service import get_tracking_analytics
from backend.modules.crystal.cameras.models import CrystalCameraEvent


@pytest.mark.asyncio
async def test_tracking_event_persists_and_aggregates_in_camera_station_scope(
    camera_database,
) -> None:
    occurred_at = datetime.now(UTC)
    async with camera_database() as db:
        camera_event = CrystalCameraEvent(
            camera_id="camera",
            event_id="frame-event",
            payload_hash="a" * 64,
            frame_number=1,
            acquired_at=occurred_at,
            result_json={},
            health_json={},
        )
        db.add(camera_event)
        await db.flush()
        db.add(
            CrystalTrackingEvent(
                camera_id="camera",
                camera_event_id=camera_event.id,
                station_id="station",
                event_key="zone-event",
                track_id="camera:session:7",
                session_id="session",
                zone_id="gate",
                zone_name="Line gate",
                event_type="line_crossing",
                direction="positive_to_negative",
                occurred_at=occurred_at,
                x=48.0,
                y=81.0,
                payload_json={"event_id": "zone-event"},
            )
        )
        await db.commit()

        summary = await get_tracking_analytics(
            db,
            user_id="user",
            station_id="station",
            camera_id="camera",
            start=occurred_at - timedelta(minutes=1),
            end=occurred_at + timedelta(minutes=1),
        )

    assert summary.total_events == 1
    assert summary.counts[0].event_type == "line_crossing"
    assert summary.counts[0].count == 1
    assert summary.recent_events[0].track_id == "camera:session:7"
