"""Camera-authenticated tracking event persistence validation."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from backend.modules.crystal.cameras.schemas import (
    RuntimeEventRequest,
    RuntimeEventResult,
    RuntimeHealthMetrics,
    RuntimeTrackingEvent,
)
from backend.modules.crystal.cameras.service import CameraService
from fastapi import HTTPException


class _NestedTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _Database:
    def __init__(self, existing=None):
        self.existing = existing
        self.entities = []

    async def scalar(self, _statement):
        return self.existing

    def begin_nested(self):
        return _NestedTransaction()

    def add(self, entity):
        self.entities.append(entity)

    async def flush(self):
        pass


def _event(*, camera_id="camera-1", track_id="camera-1:session-1:3"):
    timestamp = datetime(2026, 12, 27, tzinfo=UTC)
    tracking = RuntimeTrackingEvent(
        event_id="zone-event-1",
        event_type="line_crossing",
        zone_id="gate",
        zone_name="Gate",
        track_id=track_id,
        camera_id=camera_id,
        session_id="session-1",
        occurred_at=timestamp,
        x=50,
        y=75,
        direction="negative_to_positive",
    )
    result = RuntimeEventResult(
        model_id="model-1",
        model_version="v1",
        image_width=100,
        image_height=100,
        tracking_session_id="session-1",
        tracking_events=[tracking],
    )
    request = RuntimeEventRequest(
        event_id="frame-event-1",
        frame_number=1,
        acquired_at=timestamp,
        result=result,
        health=RuntimeHealthMetrics(
            frames_acquired=1,
            frames_inferred=1,
            frames_dropped=0,
            missed_triggers=0,
            trigger_timeouts=0,
            fps=1,
            status="running",
        ),
    )
    return request, tracking


@pytest.mark.asyncio
async def test_tracking_events_are_bound_to_authenticated_camera_and_frame() -> None:
    db = _Database()
    service = CameraService(db, repo=object(), storage=object(), inspection_repo=object())
    event, tracking = _event()
    camera = SimpleNamespace(id="camera-1", station_id="station-1")
    camera_event = SimpleNamespace(id="camera-event-row")

    await service._persist_tracking_events(camera, event, camera_event)

    assert len(db.entities) == 1
    assert db.entities[0].camera_event_id == "camera-event-row"
    assert db.entities[0].event_key == tracking.event_id
    assert db.entities[0].track_id == tracking.track_id


@pytest.mark.asyncio
async def test_tracking_events_reject_camera_identity_spoofing() -> None:
    service = CameraService(_Database(), repo=object(), storage=object(), inspection_repo=object())
    event, _tracking = _event(track_id="other-camera:session-1:3")

    with pytest.raises(HTTPException) as err:
        await service._persist_tracking_events(
            SimpleNamespace(id="camera-1", station_id="station-1"),
            event,
            SimpleNamespace(id="camera-event-row"),
        )

    assert err.value.status_code == 409


@pytest.mark.asyncio
async def test_identical_tracking_event_identity_is_idempotently_ignored() -> None:
    event, tracking = _event()
    existing = SimpleNamespace(payload_json=tracking.model_dump(mode="json"))
    db = _Database(existing=existing)
    service = CameraService(db, repo=object(), storage=object(), inspection_repo=object())

    await service._persist_tracking_events(
        SimpleNamespace(id="camera-1", station_id="station-1"),
        event,
        SimpleNamespace(id="camera-event-row"),
    )

    assert not db.entities
