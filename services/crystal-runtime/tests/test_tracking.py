from __future__ import annotations

from datetime import UTC, datetime

import numpy as np

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import (
    BoundingBox,
    Detection,
    ImageFrame,
    LatencyMetrics,
    PipelineResult,
)
from crystal_runtime.pipeline.continuous import ContinuousPipeline
from crystal_runtime.tracking.base import TrackedDetection
from crystal_runtime.tracking.bytetrack import ByteTrackAdapter
from crystal_runtime.tracking.zones import ZoneEventProcessor


def _detection(x: float, y: float, *, confidence: float = 0.9) -> Detection:
    return Detection(
        class_id=0,
        class_name="person",
        confidence=confidence,
        bbox=BoundingBox(x1=x - 5, y1=y - 20, x2=x + 5, y2=y),
    )


def _timestamp(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def test_bytetrack_adapter_preserves_id_through_occlusion_and_variable_fps() -> None:
    tracker = ByteTrackAdapter(
        frame_rate=30,
        lost_track_buffer=30,
        track_activation_threshold=0.2,
        minimum_consecutive_frames=1,
    )
    try:
        tracker.update([_detection(20, 40)], timestamp=10.0)
        first = tracker.update([_detection(21, 40)], timestamp=10.04)
        assert first[0].local_track_id >= 0
        tracker.update([], timestamp=10.21)
        resumed = tracker.update([_detection(24, 40)], timestamp=10.75)
        assert resumed[0].local_track_id == first[0].local_track_id
    finally:
        tracker.reset()


def test_line_crossing_uses_direction_and_hysteresis() -> None:
    zones = ZoneEventProcessor(
        [
            {
                "kind": "line",
                "id": "gate",
                "start": (50, 0),
                "end": (50, 100),
                "hysteresis_px": 3,
            }
        ]
    )
    updates = [(40, 1), (51, 2), (52, 3), (54, 4), (52, 5), (40, 6)]
    events = []
    for x, seconds in updates:
        tracked = TrackedDetection(_detection(x, 50), 7)
        events.extend(
            zones.update(
                [tracked],
                camera_id="camera-1",
                session_id="session-1",
                acquired_at=_timestamp(seconds),
            )
        )
    assert [event.event_type for event in events] == ["line_crossing", "line_crossing"]
    assert [event.direction for event in events] == [
        "positive_to_negative",
        "negative_to_positive",
    ]
    assert events[0].track_id == "camera-1:session-1:7"


def test_polygon_entry_exit_and_dwell_are_once_per_visit() -> None:
    zones = ZoneEventProcessor(
        [
            {
                "kind": "polygon",
                "id": "work-cell",
                "points": [(0, 0), (100, 0), (100, 100), (0, 100)],
                "hysteresis_px": 2,
                "dwell_seconds": 5,
            }
        ]
    )
    sequence = [
        (50, 50, 100),
        (50, 50, 104),
        (50, 50, 106),
        (50, 50, 107),
        (110, 50, 108),
        (50, 50, 109),
        (50, 50, 114),
    ]
    events = []
    for x, y, seconds in sequence:
        events.extend(
            zones.update(
                [TrackedDetection(_detection(x, y), 2)],
                camera_id="camera-1",
                session_id="session-1",
                acquired_at=_timestamp(seconds),
            )
        )
    assert [event.event_type for event in events] == [
        "zone_enter",
        "dwell",
        "zone_exit",
        "zone_enter",
        "dwell",
    ]
    assert events[1].dwell_seconds == 6
    assert events[1].occurred_at == _timestamp(106)


def test_zone_state_is_bounded_and_resets() -> None:
    processor = ZoneEventProcessor([], max_tracks=2, track_ttl_seconds=2)
    for local_id in range(3):
        processor.update(
            [TrackedDetection(_detection(local_id, 10), local_id)],
            camera_id="camera-1",
            session_id="session-1",
            acquired_at=_timestamp(10),
        )
    assert len(processor._states) == 2
    processor.update(
        [],
        camera_id="camera-1",
        session_id="session-1",
        acquired_at=_timestamp(13),
    )
    assert not processor._states


class _StubTracker:
    def __init__(self) -> None:
        self.updates = 0
        self.resets = 0

    def update(self, detections, *, timestamp):
        self.updates += 1
        return [TrackedDetection(item, 9) for item in detections]

    def reset(self) -> None:
        self.resets += 1


class _StubInference:
    def run_frame(self, frame, *, include_rule_candidates=False):
        return PipelineResult(
            source=frame.source,
            provider="stub",
            model_id="model",
            image_width=frame.width,
            image_height=frame.height,
            detections=[_detection(20, 40)],
            latency=LatencyMetrics(),
        )


class _Publisher:
    camera_id = "camera-1"
    station_id = "station-1"

    def __init__(self) -> None:
        self.results = []

    def publish_result(self, result, **kwargs) -> None:
        self.results.append(result)


class _FrameSource:
    def __init__(self, frames: list[ImageFrame], *, reconnect_at: int | None = None) -> None:
        self.frames = frames
        self.index = 0
        self.stream_generation = 0
        self.reconnect_at = reconnect_at

    def open(self) -> None:
        pass

    def acquire_with_reconnect(self) -> ImageFrame:
        if self.index >= len(self.frames):
            raise StopIteration
        if self.reconnect_at == self.index:
            self.stream_generation += 1
        frame = self.frames[self.index]
        self.index += 1
        return frame

    def close(self) -> None:
        pass


def _frame(seconds: int) -> ImageFrame:
    return ImageFrame(
        source="fixture",
        image=np.zeros((100, 100, 3), dtype=np.uint8),
        width=100,
        height=100,
        channels=3,
        camera_id="camera-1",
        acquired_at=_timestamp(seconds),
    )


def test_continuous_pipeline_namespaces_tracks_and_resets_session_on_reconnect() -> None:
    tracker = _StubTracker()
    publisher = _Publisher()
    source = _FrameSource([_frame(10), _frame(11), _frame(12)], reconnect_at=1)
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(
            tracking_enabled=True,
            frame_buffer_capacity=3,
            model_metadata=ModelMetadata(input_width=100, input_height=100),
        ),
        pipeline=_StubInference(),
        source=source,
        event_publisher=publisher,
        tracker=tracker,
        max_frames=3,
    )
    pipeline.start()
    assert pipeline.wait(timeout=2)
    pipeline.close()

    assert len(publisher.results) == 3
    first_session = publisher.results[0].tracking_session_id
    second_session = publisher.results[1].tracking_session_id
    assert first_session and second_session and first_session != second_session
    assert (
        publisher.results[0].detections[0].track_id != publisher.results[1].detections[0].track_id
    )
    assert publisher.results[1].tracking_session_id == publisher.results[2].tracking_session_id
    assert tracker.resets == 1


def test_triggered_inspection_does_not_advance_continuous_tracker() -> None:
    tracker = _StubTracker()
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(),
        pipeline=_StubInference(),
        source=_FrameSource([]),
        event_publisher=_Publisher(),
        tracker=tracker,
    )
    frame = _frame(20)
    frame.acquired_at = datetime.now(UTC)
    result = pipeline.trigger(frame, timeout=1)
    pipeline.close()

    assert tracker.updates == 0
    assert result.tracking_session_id is None
    assert result.detections[0].track_id is None
