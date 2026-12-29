"""Adapter for the maintained Roboflow trackers ByteTrack implementation."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Sequence

import numpy as np

from crystal_runtime.contracts import Detection
from crystal_runtime.tracking.base import TrackedDetection


class ByteTrackAdapter:
    """Translate Crystal detections to and from the isolated vendor API."""

    def __init__(
        self,
        *,
        frame_rate: float = 30.0,
        lost_track_buffer: int = 30,
        track_activation_threshold: float = 0.7,
        minimum_consecutive_frames: int = 2,
        minimum_iou_threshold: float = 0.1,
    ) -> None:
        try:
            import supervision as sv
            from trackers import ByteTrackTracker
        except ImportError as exc:
            raise RuntimeError(
                "Tracking requires the runtime 'tracking' extra (trackers==2.7.1)."
            ) from exc

        self._last_timestamp: float | None = None
        self._sv = sv
        self._tracker = ByteTrackTracker(
            frame_rate=frame_rate,
            lost_track_buffer=lost_track_buffer,
            track_activation_threshold=track_activation_threshold,
            minimum_consecutive_frames=minimum_consecutive_frames,
            minimum_iou_threshold=minimum_iou_threshold,
        )

    def update(
        self, detections: Sequence[Detection], *, timestamp: float
    ) -> list[TrackedDetection]:
        if not math.isfinite(timestamp) or (
            self._last_timestamp is not None and timestamp <= self._last_timestamp
        ):
            raise ValueError("ByteTrack timestamps must be finite and strictly increasing.")
        inputs = list(detections)
        xyxy = np.asarray(
            [[item.bbox.x1, item.bbox.y1, item.bbox.x2, item.bbox.y2] for item in inputs],
            dtype=np.float32,
        ).reshape((-1, 4))
        confidences = np.asarray([item.confidence for item in inputs], dtype=np.float32)
        class_ids = np.asarray([item.class_id for item in inputs], dtype=np.int32)
        vendor_detections = self._sv.Detections(
            xyxy=xyxy,
            confidence=confidences,
            class_id=class_ids,
        )
        tracked = self._tracker.update(vendor_detections, timestamp=timestamp)
        self._last_timestamp = timestamp

        indices_by_detection: dict[tuple[float, float, float, float, int, float], deque[int]]
        indices_by_detection = defaultdict(deque)
        for index, _item in enumerate(inputs):
            key = self._key(
                xyxy[index],
                int(class_ids[index]),
                float(confidences[index]),
            )
            indices_by_detection[key].append(index)

        results: list[TrackedDetection] = []
        track_ids = tracked.tracker_id
        if track_ids is None:
            return results
        for box, class_id, confidence, tracker_id in zip(
            tracked.xyxy, tracked.class_id, tracked.confidence, track_ids, strict=True
        ):
            indices = indices_by_detection.get(self._key(box, int(class_id), float(confidence)))
            if not indices:
                raise RuntimeError("ByteTrack returned a detection outside its input frame.")
            results.append(
                TrackedDetection(
                    detection=inputs[indices.popleft()],
                    local_track_id=int(tracker_id),
                )
            )
        return results

    @staticmethod
    def _key(
        box: np.ndarray, class_id: int, confidence: float
    ) -> tuple[float, float, float, float, int, float]:
        return (
            float(box[0]),
            float(box[1]),
            float(box[2]),
            float(box[3]),
            class_id,
            confidence,
        )

    def reset(self) -> None:
        self._tracker.reset()
        self._last_timestamp = None
