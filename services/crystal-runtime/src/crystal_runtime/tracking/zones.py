"""Bounded image-coordinate line and polygon event state."""

from __future__ import annotations

import hashlib
import math
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from crystal_runtime.contracts import TrackingZoneEvent
from crystal_runtime.tracking.base import TrackedDetection

Point = tuple[float, float]


class LineZone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["line"]
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=128)
    start: Point
    end: Point
    hysteresis_px: float = Field(default=4.0, ge=0.0, le=10000.0)

    @field_validator("start", "end")
    @classmethod
    def _finite_point(cls, point: Point) -> Point:
        if not all(math.isfinite(value) for value in point):
            raise ValueError("Line coordinates must be finite.")
        return point

    @model_validator(mode="after")
    def _line_has_length(self) -> LineZone:
        if self.start == self.end:
            raise ValueError("A line zone requires two distinct points.")
        return self


class PolygonZone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["polygon"]
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=128)
    points: list[Point] = Field(min_length=3, max_length=256)
    hysteresis_px: float = Field(default=4.0, ge=0.0, le=10000.0)
    dwell_seconds: float = Field(default=0.0, ge=0.0, le=86400.0)

    @field_validator("points")
    @classmethod
    def _polygon_has_area(cls, points: list[Point]) -> list[Point]:
        if not all(math.isfinite(value) for point in points for value in point):
            raise ValueError("Polygon coordinates must be finite.")
        if any(points[index] == points[(index + 1) % len(points)] for index in range(len(points))):
            raise ValueError("A polygon zone cannot contain a zero-length edge.")
        area = sum(
            points[index][0] * points[(index + 1) % len(points)][1]
            - points[(index + 1) % len(points)][0] * points[index][1]
            for index in range(len(points))
        )
        if abs(area) <= 1e-9:
            raise ValueError("A polygon zone requires non-collinear points.")
        return points


ZoneDefinition = Annotated[LineZone | PolygonZone, Field(discriminator="kind")]
_ZONE_ADAPTER = TypeAdapter(ZoneDefinition)


class ZoneEventProcessor:
    """Detect hysteretic transitions and one dwell event per polygon visit."""

    def __init__(
        self,
        zones: list[dict] | list[ZoneDefinition],
        *,
        max_tracks: int = 4096,
        track_ttl_seconds: float = 60.0,
    ) -> None:
        if max_tracks <= 0 or not math.isfinite(track_ttl_seconds) or track_ttl_seconds <= 0:
            raise ValueError("Zone state bounds must be positive.")
        self.zones = [
            zone
            if isinstance(zone, (LineZone, PolygonZone))
            else _ZONE_ADAPTER.validate_python(zone)
            for zone in zones
        ]
        if len({zone.id for zone in self.zones}) != len(self.zones):
            raise ValueError("Zone identifiers must be unique.")
        self.max_tracks = max_tracks
        self.track_ttl_seconds = track_ttl_seconds
        self._states: OrderedDict[str, dict[str, dict]] = OrderedDict()
        self._last_seen: dict[str, float] = {}

    def update(
        self,
        tracks: list[TrackedDetection],
        *,
        camera_id: str,
        session_id: str,
        acquired_at: datetime,
    ) -> list[TrackingZoneEvent]:
        now = acquired_at.timestamp()
        self._expire(now)
        events: list[TrackingZoneEvent] = []
        for tracked in tracks:
            if tracked.local_track_id < 0:
                continue
            track_id = f"{camera_id}:{session_id}:{tracked.local_track_id}"
            point = (
                (tracked.detection.bbox.x1 + tracked.detection.bbox.x2) / 2.0,
                tracked.detection.bbox.y2,
            )
            if not all(math.isfinite(value) for value in point):
                raise ValueError("Tracked positions must be finite.")
            track_state = self._states.setdefault(track_id, {})
            self._states.move_to_end(track_id)
            previous = self._last_seen.get(track_id)
            if previous is not None and now < previous:
                continue
            self._last_seen[track_id] = now
            for zone in self.zones:
                state = track_state.setdefault(zone.id, {})
                if isinstance(zone, LineZone):
                    event = self._line_update(
                        zone, state, point, now, camera_id, session_id, track_id
                    )
                    if event is not None:
                        events.append(event)
                else:
                    events.extend(
                        self._polygon_update(
                            zone, state, point, now, camera_id, session_id, track_id
                        )
                    )
        self._bound()
        return events

    def _line_update(
        self,
        zone: LineZone,
        state: dict,
        point: Point,
        now: float,
        camera_id: str,
        session_id: str,
        track_id: str,
    ) -> TrackingZoneEvent | None:
        start, end = zone.start, zone.end
        length = math.dist(start, end)
        signed_distance = (
            (end[0] - start[0]) * (point[1] - start[1])
            - (end[1] - start[1]) * (point[0] - start[0])
        ) / length
        if abs(signed_distance) <= zone.hysteresis_px:
            return None
        current_side = 1 if signed_distance > 0 else -1
        previous_side = state.get("side")
        previous_point, previous_distance = state.get("point"), state.get("distance")
        state.update(side=current_side, point=point, distance=signed_distance)
        if previous_side is None or previous_side == current_side:
            return None
        fraction = previous_distance / (previous_distance - signed_distance)
        crossing = (
            previous_point[0] + fraction * (point[0] - previous_point[0]),
            previous_point[1] + fraction * (point[1] - previous_point[1]),
        )
        projection = (
            (crossing[0] - start[0]) * (end[0] - start[0])
            + (crossing[1] - start[1]) * (end[1] - start[1])
        ) / length**2
        if not 0 <= projection <= 1:
            return None
        direction = "negative_to_positive" if current_side > 0 else "positive_to_negative"
        return self._event(
            zone,
            "line_crossing",
            point,
            now,
            camera_id,
            session_id,
            track_id,
            direction=direction,
        )

    def _polygon_update(
        self,
        zone: PolygonZone,
        state: dict,
        point: Point,
        now: float,
        camera_id: str,
        session_id: str,
        track_id: str,
    ) -> list[TrackingZoneEvent]:
        contained = _point_in_polygon(point, zone.points)
        boundary_distance = _distance_to_polygon(point, zone.points)
        stable_inside = contained and boundary_distance > zone.hysteresis_px
        stable_outside = not contained and boundary_distance > zone.hysteresis_px
        events: list[TrackingZoneEvent] = []
        previous_inside = state.get("inside")
        if stable_inside and previous_inside is not True:
            state["inside"] = True
            state["entered_at"] = now
            state["dwell_emitted"] = False
            events.append(
                self._event(zone, "zone_enter", point, now, camera_id, session_id, track_id)
            )
        elif stable_outside and previous_inside is True:
            state["inside"] = False
            events.append(
                self._event(zone, "zone_exit", point, now, camera_id, session_id, track_id)
            )
        if (
            isinstance(zone, PolygonZone)
            and zone.dwell_seconds > 0
            and state.get("inside") is True
            and not state.get("dwell_emitted", False)
            and now - state["entered_at"] >= zone.dwell_seconds
        ):
            state["dwell_emitted"] = True
            events.append(
                self._event(
                    zone,
                    "dwell",
                    point,
                    now,
                    camera_id,
                    session_id,
                    track_id,
                    dwell_seconds=now - state["entered_at"],
                )
            )
        return events

    @staticmethod
    def _event(
        zone: LineZone | PolygonZone,
        event_type: str,
        point: Point,
        timestamp: float,
        camera_id: str,
        session_id: str,
        track_id: str,
        *,
        direction: str | None = None,
        dwell_seconds: float | None = None,
    ) -> TrackingZoneEvent:
        occurred_at = datetime.fromtimestamp(timestamp, UTC)
        key = (
            f"{camera_id}:{session_id}:{track_id}:{zone.id}:{event_type}:"
            f"{direction or ''}:{timestamp:.6f}"
        )
        event_id = hashlib.sha256(key.encode()).hexdigest()
        return TrackingZoneEvent(
            event_id=event_id,
            event_type=event_type,
            zone_id=zone.id,
            zone_name=zone.name,
            track_id=track_id,
            camera_id=camera_id,
            session_id=session_id,
            occurred_at=occurred_at,
            x=point[0],
            y=point[1],
            direction=direction,
            dwell_seconds=dwell_seconds,
        )

    def _expire(self, now: float) -> None:
        expired = [
            track_id
            for track_id, last_seen in self._last_seen.items()
            if now - last_seen > self.track_ttl_seconds
        ]
        for track_id in expired:
            self._last_seen.pop(track_id, None)
            self._states.pop(track_id, None)

    def _bound(self) -> None:
        while len(self._states) > self.max_tracks:
            oldest, _ = self._states.popitem(last=False)
            self._last_seen.pop(oldest, None)

    def reset(self) -> None:
        self._states.clear()
        self._last_seen.clear()


def _point_in_polygon(point: Point, polygon: list[Point]) -> bool:
    x, y = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        if (current[1] > y) != (previous[1] > y):
            crossing_x = (previous[0] - current[0]) * (y - current[1]) / (
                previous[1] - current[1]
            ) + current[0]
            if x < crossing_x:
                inside = not inside
        previous = current
    return inside


def _distance_to_polygon(point: Point, polygon: list[Point]) -> float:
    return min(
        _distance_to_segment(point, polygon[index], polygon[(index + 1) % len(polygon)])
        for index in range(len(polygon))
    )


def _distance_to_segment(point: Point, start: Point, end: Point) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length_squared = dx * dx + dy * dy
    projection = max(
        0.0,
        min(
            1.0,
            ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length_squared,
        ),
    )
    closest = (start[0] + projection * dx, start[1] + projection * dy)
    return math.dist(point, closest)
