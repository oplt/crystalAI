"""Vendor-independent contracts for continuous object tracking."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from crystal_runtime.contracts import Detection


@dataclass(frozen=True)
class TrackedDetection:
    detection: Detection
    local_track_id: int


class Tracker(Protocol):
    """Minimal tracker boundary; vendor types stay inside adapter modules."""

    def update(
        self, detections: Sequence[Detection], *, timestamp: float
    ) -> list[TrackedDetection]: ...

    def reset(self) -> None: ...
