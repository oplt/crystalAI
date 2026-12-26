"""Pydantic schemas for server-side Crystal inspection yield and disposition analytics."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.modules.crystal.inspections.schemas import InspectionStatusResponse

OPERATIONAL_YIELD_METRIC_NAME = "operational_yield"
OPERATIONAL_YIELD_FORMULA = "accepted / (accepted + rejected)"


class InspectionDispositionCounts(BaseModel):
    """Explicit disposition counts across one bounded inspection window."""

    model_config = ConfigDict(extra="forbid")

    total: int = Field(ge=0)
    completed: int = Field(ge=0)
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    review: int = Field(ge=0)
    error: int = Field(ge=0)
    pending: int = Field(ge=0)


class YieldBucket(BaseModel):
    """One timezone-aligned time bucket of inspection dispositions and yield."""

    model_config = ConfigDict(extra="forbid")

    bucket_start: datetime
    bucket_end: datetime
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    review: int = Field(ge=0)
    error: int = Field(ge=0)
    pending: int = Field(ge=0)
    operational_yield: float | None = Field(default=None, ge=0.0, le=1.0)
    operational_yield_pct: float | None = Field(default=None, ge=0.0, le=100.0)


class InspectionAnalyticsResponse(BaseModel):
    """Bounded operational yield aggregate with explicit exclusions and recent attention."""

    model_config = ConfigDict(extra="forbid")

    metric_name: Literal["operational_yield"] = OPERATIONAL_YIELD_METRIC_NAME
    metric_formula: str = OPERATIONAL_YIELD_FORMULA
    first_pass_yield_supported: Literal[False] = False
    window_start: datetime
    window_end: datetime
    timezone: str
    bucket: Literal["hour", "day"]
    station_id: str | None = None
    counts: InspectionDispositionCounts
    accepted_count: int = Field(ge=0)
    rejected_count: int = Field(ge=0)
    excluded_review_count: int = Field(ge=0)
    excluded_error_count: int = Field(ge=0)
    operational_yield: float | None = Field(default=None, ge=0.0, le=1.0)
    operational_yield_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    average_inference_ms: float | None = Field(default=None, ge=0.0)
    series: list[YieldBucket] = Field(default_factory=list)
    recent_attention: list[InspectionStatusResponse] = Field(default_factory=list)


class TrackingEventCount(BaseModel):
    """Aggregated count for one event type and configured zone."""

    model_config = ConfigDict(extra="forbid")

    zone_id: str
    zone_name: str
    event_type: Literal["line_crossing", "zone_enter", "zone_exit", "dwell"]
    count: int = Field(ge=0)


class TrackingEventItem(BaseModel):
    """Recent persisted camera tracking event."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: str
    camera_id: str
    station_id: str
    event_key: str
    track_id: str
    session_id: str
    zone_id: str
    zone_name: str
    event_type: Literal["line_crossing", "zone_enter", "zone_exit", "dwell"]
    direction: str | None
    occurred_at: datetime
    x: float
    y: float
    dwell_seconds: float | None


class TrackingAnalyticsResponse(BaseModel):
    """Bounded workspace-scoped single-camera tracking and zone event summary."""

    model_config = ConfigDict(extra="forbid")

    window_start: datetime
    window_end: datetime
    station_id: str | None = None
    camera_id: str | None = None
    total_events: int = Field(ge=0)
    counts: list[TrackingEventCount] = Field(default_factory=list)
    recent_events: list[TrackingEventItem] = Field(default_factory=list, max_length=100)
