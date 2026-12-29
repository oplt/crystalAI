from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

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


def _frame(seconds: float) -> ImageFrame:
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


def _tracking_sequence() -> dict:
    path = Path(__file__).parent / "fixtures" / "tracking_sequence_v1" / "sequence.json"
    return json.loads(path.read_text(encoding="utf-8"))


class _SequenceInference:
    def __init__(self, sequence: dict) -> None:
        self._points: dict[float, list[float] | None] = {
            float(item["t"]): item["detection"] for item in sequence["frames"]
        }

    def run_frame(self, frame, *, include_rule_candidates=False):
        point = self._points[frame.acquired_at.timestamp()]
        detections = [_detection(point[0], point[1])] if point is not None else []
        return PipelineResult(
            source=frame.source,
            provider="stub",
            model_id="sequence",
            image_width=frame.width,
            image_height=frame.height,
            detections=detections,
            latency=LatencyMetrics(),
        )


class _SequenceSource:
    camera_id = "camera-1"
    station_id = "station-1"

    def __init__(self, sequence: dict) -> None:
        self._frames: list[tuple[ImageFrame, bool]] = []
        for item in sequence["frames"]:
            frame = _frame(float(item["t"]))
            self._frames.append((frame, bool(item.get("reconnect", False))))
        self._index = 0
        self.stream_generation = 0

    def open(self) -> None:
        pass

    def acquire_with_reconnect(self) -> ImageFrame:
        if self._index >= len(self._frames):
            raise StopIteration
        frame, reconnect = self._frames[self._index]
        if reconnect:
            self.stream_generation += 1
        self._index += 1
        return frame

    def close(self) -> None:
        pass


def test_fixed_annotated_sequence_tracks_through_occlusion_and_reconnect() -> None:
    sequence = _tracking_sequence()
    tracker = ByteTrackAdapter(
        frame_rate=sequence["fps"],
        lost_track_buffer=30,
        track_activation_threshold=0.2,
        minimum_consecutive_frames=1,
    )
    publisher = _Publisher()
    source = _SequenceSource(sequence)
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(
            tracking_enabled=True,
            tracking_zones=[sequence["zone"]],
            frame_buffer_capacity=64,
            model_metadata=ModelMetadata(input_width=100, input_height=100),
        ),
        pipeline=_SequenceInference(sequence),
        source=source,
        event_publisher=publisher,
        tracker=tracker,
        max_frames=len(sequence["frames"]),
    )
    try:
        pipeline.start()
        assert pipeline.wait(timeout=5)
    finally:
        pipeline.close()

    results = publisher.results
    assert len(results) == len(sequence["frames"])
    # The track survives the occlusion gap (frames 8-9 have no detection).
    before_occlusion = results[7].detections[0].track_id
    after_occlusion = results[10].detections[0].track_id
    assert before_occlusion is not None and before_occlusion == after_occlusion

    # Reconnect starts a new session and a new namespaced track identity.
    sessions = [result.tracking_session_id for result in results]
    assert len(set(sessions[0:13])) == 1
    assert sessions[13] is not None and sessions[13] != sessions[0]
    assert set(sessions[13:]) == {sessions[13]}
    assert results[12].detections[0].track_id != results[14].detections[0].track_id

    events = [event for result in results for event in result.tracking_events]
    assert [(event.event_type, event.direction) for event in events] == [
        ("line_crossing", "positive_to_negative"),
        ("line_crossing", "positive_to_negative"),
    ]
    assert [event.session_id for event in events] == [sessions[0], sessions[13]]
    assert len({event.event_id for event in events}) == len(events)
    assert all(event.track_id.startswith(f"camera-1:{event.session_id}:") for event in events)


def test_replayed_crossing_frame_does_not_duplicate_event() -> None:
    zones = ZoneEventProcessor([_tracking_sequence()["zone"]])
    first = zones.update(
        [TrackedDetection(_detection(42, 50), 5)],
        camera_id="camera-1",
        session_id="session-1",
        acquired_at=_timestamp(10.0),
    )
    crossing = zones.update(
        [TrackedDetection(_detection(54, 50), 5)],
        camera_id="camera-1",
        session_id="session-1",
        acquired_at=_timestamp(10.1),
    )
    replay = zones.update(
        [TrackedDetection(_detection(54, 50), 5)],
        camera_id="camera-1",
        session_id="session-1",
        acquired_at=_timestamp(10.1),
    )
    assert first == []
    assert [event.event_type for event in crossing] == ["line_crossing"]
    assert replay == []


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


def _scoped_pipeline():
    tracker = _StubTracker()
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(tracking_enabled=True),
        pipeline=_StubInference(),
        source=_FrameSource([]),
        event_publisher=_Publisher(),
        tracker=tracker,
    )
    return pipeline, tracker


def test_tracking_changes_camera_and_model_scope_before_reusing_vendor_ids():
    pipeline, tracker = _scoped_pipeline()
    frame = _frame(10)
    first = _StubInference().run_frame(frame)
    pipeline._apply_tracking(first, frame)
    other = _frame(11).model_copy(update={"camera_id": "camera-2"})
    second = _StubInference().run_frame(other)
    pipeline._apply_tracking(second, other)
    third = _StubInference().run_frame(_frame(12))
    third.model_version = "replacement"
    pipeline._apply_tracking(third, _frame(12))
    assert (
        len({first.tracking_session_id, second.tracking_session_id, third.tracking_session_id}) == 3
    )
    assert tracker.resets == 2


def test_out_of_order_tracking_is_rejected_and_major_clock_jump_gets_new_session():
    pipeline, tracker = _scoped_pipeline()
    frame = _frame(100)
    first = _StubInference().run_frame(frame)
    pipeline._apply_tracking(first, frame)
    for seconds in (100, 99):
        with pytest.raises(ValueError, match="increasing"):
            pipeline._apply_tracking(_StubInference().run_frame(_frame(seconds)), _frame(seconds))
    assert tracker.updates == 1
    jumped = _StubInference().run_frame(_frame(1))
    pipeline._apply_tracking(jumped, _frame(1))
    assert first.tracking_session_id != jumped.tracking_session_id
    assert tracker.resets == 1


def test_crossing_extension_outside_finite_line_is_not_counted():
    processor = ZoneEventProcessor(
        [{"kind": "line", "id": "short", "start": (50, 0), "end": (50, 20), "hysteresis_px": 1}]
    )
    events = []
    for seconds, x in enumerate((40, 60)):
        events.extend(
            processor.update(
                [TrackedDetection(_detection(x, 80), 1)],
                camera_id="camera",
                session_id="session",
                acquired_at=_timestamp(seconds),
            )
        )
    assert events == []


@pytest.mark.parametrize("timestamp", [1.0, 0.0, float("nan"), float("inf")])
def test_bytetrack_rejects_repeated_reordered_and_nonfinite_timestamps(timestamp):
    tracker = ByteTrackAdapter()
    tracker.update([], timestamp=1.0)
    with pytest.raises(ValueError, match="increasing"):
        tracker.update([], timestamp=timestamp)
    tracker.reset()
    tracker.update([], timestamp=0.0)


def test_zone_coordinates_must_be_finite():
    with pytest.raises(ValueError, match="finite"):
        ZoneEventProcessor(
            [{"kind": "line", "id": "invalid", "start": [float("nan"), 0], "end": [1, 1]}]
        )
