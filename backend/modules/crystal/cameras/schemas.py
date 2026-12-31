"""Typed browser and standalone-runtime contracts for Crystal cameras."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from backend.modules.crystal.cameras.health import camera_connection_state
from backend.modules.crystal.cameras.models import CameraSourceType, CameraStatus
from backend.modules.crystal.inspections.models import InspectionDecision
from backend.modules.crystal.inspections.schemas import (
    InspectionLineageContract,
    RuleEvaluationContract,
    RuntimeDetection,
    StageResultContract,
)

MAX_SOURCE_CONFIG_BYTES = 16 * 1024
MAX_PREVIEW_BYTES = 2 * 1024 * 1024
MAX_PREVIEW_BASE64_LENGTH = 4 * ((MAX_PREVIEW_BYTES + 2) // 3) + 16
MAX_RUNTIME_DETECTIONS = 1000
_IMAGE_DIMENSION_COUNT = 2


def _validate_source_config(value: dict[str, Any]) -> dict[str, Any]:
    try:
        serialized = json.dumps(
            value, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("source_config must be a bounded JSON object.") from exc
    if len(serialized) > MAX_SOURCE_CONFIG_BYTES:
        raise ValueError(f"source_config exceeds {MAX_SOURCE_CONFIG_BYTES} bytes.")
    return value


class CameraCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    station_id: str = Field(min_length=1, max_length=36)
    name: str = Field(min_length=1, max_length=128)
    source_type: CameraSourceType
    source_config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_config")
    @classmethod
    def _source_config_is_bounded(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validate_source_config(value)


class CameraUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    station_id: str | None = Field(default=None, min_length=1, max_length=36)
    name: str | None = Field(default=None, min_length=1, max_length=128)
    source_type: CameraSourceType | None = None
    source_config: dict[str, Any] | None = None
    status: CameraStatus | None = None

    @field_validator("source_config")
    @classmethod
    def _source_config_is_bounded(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_source_config(value) if value is not None else None


class RuntimeRegisterRequest(CameraCreate):
    """Register a runtime for a new camera or attach to a matching existing one."""

    camera_id: str | None = Field(default=None, min_length=1, max_length=36)


class CameraResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    station_id: str
    name: str
    source_type: CameraSourceType
    source_config_json: dict[str, Any]
    status: str
    last_heartbeat_at: datetime | None
    preview_updated_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def connection_status(self) -> CameraResponse:
        self.status, _ = camera_connection_state(self.status, self.last_heartbeat_at)
        return self


class RuntimeRegisterResponse(BaseModel):
    camera_id: str
    token: str


class RuntimeStartResponse(BaseModel):
    camera_id: str
    status: str
    message: str


class RuntimeEngineCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    available: bool
    version: str | None = Field(default=None, max_length=256)
    reason: str | None = Field(default=None, max_length=500)


class RuntimeHealthMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frames_acquired: int = Field(ge=0)
    frames_inferred: int = Field(ge=0)
    frames_dropped: int = Field(ge=0)
    missed_triggers: int = Field(ge=0)
    trigger_timeouts: int = Field(ge=0)
    fps: float = Field(ge=0, le=1000)
    status: str = Field(min_length=1, max_length=32)
    last_error: str | None = Field(default=None, max_length=500)
    last_frame_at: datetime | None = None
    desired_deployment_generation: str | None = Field(default=None, max_length=128)
    applied_deployment_generation: str | None = Field(default=None, max_length=128)
    continuous_queue_backlog: int = Field(default=0, ge=0)
    continuous_queue_oldest_age_seconds: float = Field(default=0.0, ge=0.0)
    trigger_queue_backlog: int = Field(default=0, ge=0)
    trigger_queue_oldest_age_seconds: float = Field(default=0.0, ge=0.0)
    spool_backlog: int = Field(default=0, ge=0)
    spool_bytes: int = Field(default=0, ge=0)
    spool_oldest_age_seconds: float = Field(default=0.0, ge=0.0)
    reconnects: int = Field(default=0, ge=0)
    delivery_failures: int = Field(default=0, ge=0)
    provider: str | None = Field(default=None, max_length=64)
    engine_capabilities: dict[str, RuntimeEngineCapability] = Field(
        default_factory=dict, max_length=16
    )

    @model_validator(mode="after")
    def engine_names_match_keys(self) -> RuntimeHealthMetrics:
        if any(name != capability.name for name, capability in self.engine_capabilities.items()):
            raise ValueError("Engine capability names must match their keys.")
        return self


class RuntimeHeartbeatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(min_length=1, max_length=32)
    metrics: RuntimeHealthMetrics


class RuntimeTrackingEvent(BaseModel):
    """One typed and idempotent runtime zone event."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=64)
    event_type: Literal["line_crossing", "zone_enter", "zone_exit", "dwell"]
    zone_id: str = Field(min_length=1, max_length=128)
    zone_name: str = Field(default="", max_length=128)
    track_id: str = Field(min_length=1, max_length=384)
    camera_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    occurred_at: datetime
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    direction: Literal["negative_to_positive", "positive_to_negative"] | None = None
    dwell_seconds: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_type_details(self) -> RuntimeTrackingEvent:
        if self.event_type == "line_crossing" and self.direction is None:
            raise ValueError("A line crossing requires a direction.")
        if self.event_type != "line_crossing" and self.direction is not None:
            raise ValueError("Only line crossings may include a direction.")
        if (self.event_type == "dwell") != (self.dwell_seconds is not None):
            raise ValueError("Only dwell events may include dwell_seconds.")
        return self


class CameraHealthResponse(BaseModel):
    camera_id: str
    status: str
    last_heartbeat_at: datetime | None
    metrics: dict[str, Any]
    stale: bool
    latest_frame_number: int | None = None
    latest_result: RuntimeEventResult | None = None
    preview_matches_result: bool = False


class RuntimeRecipeResponse(BaseModel):
    camera_id: str
    station_id: str
    deployment_id: str
    recipe_id: str
    recipe_version_id: str
    model_id: str
    model_version_id: str
    recipe_version: str
    model_version: str
    checksum: str
    deployment_generation: str | None = Field(default=None, max_length=128)
    model_checksum: str | None = None
    rules: list[dict[str, Any]]
    preprocessing: dict[str, Any]
    regions_of_interest: list[dict[str, Any]]
    timeout_settings: dict[str, Any]
    evidence_retention: dict[str, Any]
    stages: list[dict[str, Any]] = Field(default_factory=list)
    model_metadata: dict[str, Any] = Field(default_factory=dict)
    tracking_zones: list[dict[str, Any]] = Field(default_factory=list, max_length=128)


class RuntimeEventResult(BaseModel):
    """Runtime result payload using the existing detection/rule contracts."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    model_id: str = Field(min_length=1, max_length=128)
    model_version: str = Field(min_length=1, max_length=64)
    image_width: int = Field(gt=0, validation_alias=AliasChoices("image_width", "width"))
    image_height: int = Field(gt=0, validation_alias=AliasChoices("image_height", "height"))
    detections: list[RuntimeDetection] = Field(
        default_factory=list, max_length=MAX_RUNTIME_DETECTIONS
    )
    inference_latency_ms: float | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("inference_latency_ms", "inference_time_ms", "inference_ms"),
    )
    end_to_end_latency_ms: float | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("end_to_end_latency_ms", "total_ms"),
    )
    latency: dict[str, Any] | None = None
    rule_evaluation: RuleEvaluationContract | None = None
    stage_results: list[StageResultContract] = Field(default_factory=list, max_length=20)
    lineage: InspectionLineageContract = Field(default_factory=InspectionLineageContract)
    tracking_session_id: str | None = Field(default=None, min_length=1, max_length=128)
    tracking_events: list[RuntimeTrackingEvent] = Field(default_factory=list, max_length=100)
    error_message: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def _normalize_image_dimensions(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        dimensions = value.get("image_dimensions")
        if isinstance(dimensions, dict):
            value = dict(value)
            value.setdefault("image_width", dimensions.get("width"))
            value.setdefault("image_height", dimensions.get("height"))
        elif isinstance(dimensions, (list, tuple)) and len(dimensions) == _IMAGE_DIMENSION_COUNT:
            value = dict(value)
            value.setdefault("image_width", dimensions[0])
            value.setdefault("image_height", dimensions[1])
        return value

    @model_validator(mode="after")
    def _normalize_latency(self) -> RuntimeEventResult:
        if self.latency:
            if self.inference_latency_ms is None:
                value = self.latency.get("inference_ms", self.latency.get("inference_time_ms"))
                if isinstance(value, (int, float)) and value >= 0:
                    self.inference_latency_ms = float(value)
            if self.end_to_end_latency_ms is None:
                value = self.latency.get("total_ms")
                if isinstance(value, (int, float)) and value >= 0:
                    self.end_to_end_latency_ms = float(value)
        return self

    @model_validator(mode="after")
    def _validate_rule_evaluation(self) -> RuntimeEventResult:
        evaluation = self.rule_evaluation
        if (
            self.error_message
            and evaluation is not None
            and evaluation.decision != InspectionDecision.ERROR
        ):
            raise ValueError("An execution error requires an ERROR decision.")
        if evaluation is None or evaluation.decision == InspectionDecision.ERROR:
            return self
        expected = InspectionDecision.PASS
        for result in evaluation.results:
            if result.passed:
                continue
            expected = (
                InspectionDecision.FAIL
                if result.decision_on_fail == "FAIL"
                else InspectionDecision.REVIEW
            )
            break
        if evaluation.decision != expected:
            raise ValueError("Rule evaluation decision is inconsistent with its results.")
        return self

    @model_validator(mode="after")
    def _validate_tracking_events(self) -> RuntimeEventResult:
        if self.tracking_events and self.tracking_session_id is None:
            raise ValueError("Tracking events require a tracking session identity.")
        event_ids = [item.event_id for item in self.tracking_events]
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("Tracking event IDs must be unique within a frame.")
        for event in self.tracking_events:
            if event.session_id != self.tracking_session_id:
                raise ValueError("Tracking event session does not match the result session.")
            if event.x > self.image_width or event.y > self.image_height:
                raise ValueError("Tracking event coordinates exceed the original image bounds.")
        return self


class RuntimeEventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=128)
    frame_number: int = Field(ge=0)
    acquired_at: datetime
    result: RuntimeEventResult
    health: RuntimeHealthMetrics
    inspection_id: str | None = Field(default=None, min_length=1, max_length=36)
    recipe_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    model_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    preview_base64: str | None = Field(default=None, max_length=MAX_PREVIEW_BASE64_LENGTH)


class RuntimeEventResponse(BaseModel):
    status: Literal["accepted", "duplicate"]
    inspection_id: str | None
