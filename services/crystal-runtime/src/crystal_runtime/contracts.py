"""Typed inference, acquisition, and runtime communication contracts."""

from __future__ import annotations

import base64
import binascii
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

import numpy as np
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)


class BoundingBox(BaseModel):
    """Axis-aligned bounding box in original image pixel coordinates (xyxy)."""

    x1: float
    y1: float
    x2: float
    y2: float

    @model_validator(mode="before")
    @classmethod
    def _from_xyxy_list(cls, value: Any) -> Any:
        """Accept the public JSON xyxy list as well as object input."""
        if isinstance(value, (list, tuple)) and len(value) == 4:
            return {"x1": value[0], "y1": value[1], "x2": value[2], "y2": value[3]}
        return value

    @property
    def width(self) -> float:
        return max(0.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(0.0, self.y2 - self.y1)

    @property
    def area(self) -> float:
        return self.width * self.height

    @model_serializer
    def _serialize_xyxy(self) -> list[float]:
        """Serialize boxes using the public [x1, y1, x2, y2] convention."""
        return [self.x1, self.y1, self.x2, self.y2]


class Detection(BaseModel):
    """Single object detection result."""

    class_id: int = Field(ge=0)
    label: str = ""
    class_name: str = ""
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: BoundingBox
    track_id: str | None = Field(default=None, min_length=1, max_length=384)
    mask: list[list[float]] | None = None
    anomaly_score: float | None = Field(default=None, ge=0.0)
    heatmap: list[list[float]] | None = None
    area_px: float | None = Field(default=None, ge=0.0)
    measurements: dict[str, float] = Field(default_factory=dict)
    text: str | None = None
    text_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _sync_label_and_class_name(self) -> Detection:
        if self.class_name and not self.label:
            self.label = self.class_name
        elif self.label and not self.class_name:
            self.class_name = self.label
        elif not self.label and not self.class_name:
            raise ValueError("Either 'label' or 'class_name' must be provided.")
        elif self.label != self.class_name:
            raise ValueError("conflicting 'label' and 'class_name' values")
        return self


class LatencyMetrics(BaseModel):
    """Stage-by-stage latency measurements in milliseconds."""

    acquisition_ms: float = Field(default=0.0, ge=0.0)
    preprocessing_ms: float = Field(default=0.0, ge=0.0)
    inference_ms: float = Field(default=0.0, ge=0.0)
    postprocessing_ms: float = Field(default=0.0, ge=0.0)
    total_ms: float = Field(default=0.0, ge=0.0)


class ImageFrame(BaseModel):
    """Acquired image frame with source metadata."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    source: str
    image: np.ndarray
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    channels: int = Field(gt=0)
    frame_number: int = Field(default=0, ge=0)
    source_generation: int | None = Field(default=None, ge=0)
    acquired_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    camera_id: str | None = Field(default=None, min_length=1, max_length=128)
    trigger_id: str | None = Field(default=None, min_length=1, max_length=128)
    acquisition_started_at: datetime | None = None
    acquisition_ended_at: datetime | None = None

    @model_validator(mode="after")
    def _validate_acquisition_window(self) -> ImageFrame:
        if (
            self.acquisition_started_at is not None
            and self.acquisition_ended_at is not None
            and self.acquisition_ended_at < self.acquisition_started_at
        ):
            raise ValueError("acquisition_ended_at must not precede acquisition_started_at")
        return self


class PreprocessMetadata(BaseModel):
    """Metadata required to restore coordinates back to original image space."""

    original_width: int = Field(gt=0)
    original_height: int = Field(gt=0)
    input_width: int = Field(gt=0)
    input_height: int = Field(gt=0)
    scale_x: float = Field(gt=0.0)
    scale_y: float = Field(gt=0.0)
    pad_x: float = Field(default=0.0, ge=0.0)
    pad_y: float = Field(default=0.0, ge=0.0)
    crop_x: float = Field(default=0.0, ge=0.0)
    crop_y: float = Field(default=0.0, ge=0.0)


class PreprocessedTensor(BaseModel):
    """Preprocessed NCHW float32 tensor and coordinate restoration metadata."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    tensor: np.ndarray
    metadata: PreprocessMetadata


class InferenceResult(BaseModel):
    """Raw output from an inference provider."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    raw_outputs: dict[str, np.ndarray]
    provider_name: str
    model_id: str
    model_version: str = Field(default="demo-v1")
    inference_time_ms: float = Field(default=0.0, ge=0.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TrackingZoneEvent(BaseModel):
    """One idempotent zone transition in original image pixel coordinates."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=64)
    event_type: Literal["line_crossing", "zone_enter", "zone_exit", "dwell"]
    zone_id: str = Field(min_length=1, max_length=128)
    zone_name: str = Field(default="", max_length=128)
    track_id: str = Field(min_length=1, max_length=384)
    camera_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    occurred_at: datetime
    x: float = Field(ge=0.0)
    y: float = Field(ge=0.0)
    direction: str | None = Field(default=None, max_length=64)
    dwell_seconds: float | None = Field(default=None, ge=0.0)


class PipelineResult(BaseModel):
    """Final structured output of the sequential inference pipeline."""

    source: str
    provider: str
    model_id: str
    model_version: str = Field(default="demo-v1")
    contract_version: str = "1.0"
    inspection_id: str | None = None
    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    inference_time_ms: float = Field(default=0.0, ge=0.0)
    runtime: dict[str, Any] = Field(default_factory=dict)
    detections: list[Detection] = Field(default_factory=list)
    tracking_session_id: str | None = None
    tracking_events: list[TrackingZoneEvent] = Field(default_factory=list, max_length=100)
    # Rule evaluation uses uncapped, unfiltered candidates without changing the
    # public inference result schema.
    rule_detections: list[Detection] = Field(default_factory=list, exclude=True)
    latency: LatencyMetrics
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


MAX_SOURCE_CONFIG_BYTES = 16 * 1024
MAX_PREVIEW_BYTES = 2 * 1024 * 1024
MAX_PREVIEW_BASE64_LENGTH = 4 * ((MAX_PREVIEW_BYTES + 2) // 3) + 16


class SourceType(StrEnum):
    """Acquisition source types supported by the Step 7 runtime."""

    MP4 = "mp4"
    USB = "usb"
    RTSP = "rtsp"


class DropPolicy(StrEnum):
    """Behavior when the continuous frame buffer is full."""

    BLOCK = "block"
    DROP_OLDEST = "drop_oldest"
    DROP_NEWEST = "drop_newest"


class RuntimeEngineCapability(BaseModel):
    """Observed availability of one runtime stage engine."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    available: bool
    version: str | None = Field(default=None, max_length=256)
    reason: str | None = Field(default=None, max_length=500)


class RuntimeHealth(BaseModel):
    """Runtime and camera counters sent in heartbeats and event envelopes."""

    model_config = ConfigDict(extra="ignore")

    frames_acquired: int = Field(default=0, ge=0)
    frames_inferred: int = Field(default=0, ge=0)
    frames_dropped: int = Field(default=0, ge=0)
    missed_triggers: int = Field(default=0, ge=0)
    trigger_timeouts: int = Field(default=0, ge=0)
    fps: float = Field(default=0.0, ge=0.0, le=1000.0)
    status: str = Field(default="idle", min_length=1, max_length=32)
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


class RuntimeRegistrationRequest(BaseModel):
    """Browser-authorized registration payload; project scope is server-resolved."""

    model_config = ConfigDict(extra="forbid")

    project_id: str | None = Field(default=None, exclude=True, min_length=1, max_length=128)
    station_id: str = Field(min_length=1, max_length=36)
    name: str = Field(min_length=1, max_length=128)
    source_type: SourceType
    source_config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_config")
    @classmethod
    def _validate_source_config_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            size = len(
                json.dumps(
                    value, separators=(",", ":"), ensure_ascii=False, allow_nan=False
                ).encode("utf-8")
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("source_config must be a bounded JSON object") from exc
        if size > MAX_SOURCE_CONFIG_BYTES:
            raise ValueError("source_config exceeds the bounded JSON size limit")
        return value


class RuntimeRegistrationResponse(BaseModel):
    """One-time registration credentials returned to the runtime operator."""

    camera_id: str = Field(min_length=1)
    token: str = Field(min_length=1)


class HeartbeatRequest(BaseModel):
    """Authenticated runtime heartbeat payload."""

    status: str = Field(min_length=1, max_length=32)
    metrics: RuntimeHealth


class RuntimeEventResult(BaseModel):
    """Runtime result embedded in an event, retaining the inference contract."""

    model_config = ConfigDict(extra="allow")

    contract_version: str = "1.0"
    model_id: str = Field(min_length=1, max_length=128)
    model_version: str = Field(default="demo-v1", min_length=1, max_length=64)
    image_width: int = Field(gt=0, validation_alias=AliasChoices("image_width", "width"))
    image_height: int = Field(gt=0, validation_alias=AliasChoices("image_height", "height"))
    inference_time_ms: float = Field(
        default=0.0,
        ge=0.0,
        validation_alias=AliasChoices("inference_time_ms", "inference_latency_ms", "inference_ms"),
    )
    detections: list[Detection] = Field(default_factory=list)
    latency: LatencyMetrics | None = Field(default_factory=LatencyMetrics)
    rule_evaluation: dict[str, Any] | None = None
    inspection_id: str | None = None
    tracking_session_id: str | None = Field(default=None, min_length=1, max_length=128)
    tracking_events: list[TrackingZoneEvent] = Field(default_factory=list, max_length=100)
    error_message: str | None = Field(default=None, max_length=2000)

    @classmethod
    def from_pipeline(
        cls,
        result: PipelineResult | dict[str, Any] | RuntimeEventResult,
        *,
        rule_evaluation: Any = None,
    ) -> RuntimeEventResult:
        """Convert a sequential pipeline result without losing detections/boxes."""
        if isinstance(result, cls):
            if rule_evaluation is not None:
                return result.model_copy(update={"rule_evaluation": _json_value(rule_evaluation)})
            return result
        if isinstance(result, PipelineResult):
            payload = result.model_dump(mode="json")
        else:
            payload = dict(result)
        if rule_evaluation is not None:
            payload["rule_evaluation"] = _json_value(rule_evaluation)
        return cls.model_validate(payload)


class RuntimeEvent(BaseModel):
    """Idempotent runtime event envelope required by control-plane ingestion."""

    model_config = ConfigDict(extra="ignore")

    event_id: str = Field(min_length=1, max_length=128)
    frame_number: int = Field(ge=0)
    acquired_at: datetime
    result: RuntimeEventResult
    health: RuntimeHealth
    # Scope is derived from the bearer token by the control plane. These attributes
    # remain useful locally but are excluded from the machine event envelope.
    camera_id: str | None = Field(default=None, exclude=True)
    station_id: str | None = Field(default=None, exclude=True)
    inspection_id: str | None = Field(default=None, min_length=1, max_length=36)
    recipe_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    model_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    preview_base64: str | None = Field(default=None, max_length=MAX_PREVIEW_BASE64_LENGTH)

    @field_validator("preview_base64")
    @classmethod
    def _validate_preview(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if len(value) > MAX_PREVIEW_BASE64_LENGTH:
            raise ValueError("preview_base64 exceeds the bounded JPEG size limit")
        try:
            decoded = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("preview_base64 must be valid base64") from exc
        if len(decoded) > MAX_PREVIEW_BYTES:
            raise ValueError("preview_base64 exceeds the bounded JPEG size limit")
        if (
            len(decoded) < 4
            or not decoded.startswith(b"\xff\xd8\xff")
            or not decoded.endswith(b"\xff\xd9")
        ):
            raise ValueError("preview_base64 must contain a JPEG image")
        return value

    @classmethod
    def from_pipeline(
        cls,
        result: PipelineResult | dict[str, Any] | RuntimeEventResult,
        *,
        event_id: str,
        frame_number: int,
        acquired_at: datetime,
        health: RuntimeHealth,
        rule_evaluation: Any = None,
        **kwargs: Any,
    ) -> RuntimeEvent:
        """Build an event while preserving a stable caller-supplied event id."""
        return cls(
            event_id=event_id,
            frame_number=frame_number,
            acquired_at=acquired_at,
            result=RuntimeEventResult.from_pipeline(result, rule_evaluation=rule_evaluation),
            health=health,
            **kwargs,
        )


class RuntimeEventResponse(BaseModel):
    """Idempotent ingestion response returned by the control plane."""

    status: Literal["accepted", "duplicate"]
    inspection_id: str | None = None


class ActiveRecipe(BaseModel):
    """Active deployment recipe returned by ``GET /cameras/runtime/recipe``."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    camera_id: str | None = None
    station_id: str | None = None
    deployment_id: str | None = None
    recipe_id: str | None = None
    recipe_version_id: str = Field(min_length=1)
    model_version_id: str = Field(min_length=1)
    model_id: str | None = None
    model_version: str | None = None
    recipe_version: str | None = None
    checksum: str = Field(default="", max_length=256)
    deployment_generation: str | None = Field(default=None, max_length=128)
    model_checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    rules: list[dict[str, Any]] = Field(
        default_factory=list,
        validation_alias=AliasChoices("rules", "rules_json"),
    )
    preprocessing: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("preprocessing", "preprocessing_json"),
    )
    regions_of_interest: list[dict[str, Any]] = Field(
        default_factory=list,
        validation_alias=AliasChoices("regions_of_interest", "regions", "regions_of_interest_json"),
    )
    timeout_settings: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("timeout_settings", "timeout", "timeout_settings_json"),
    )
    evidence_retention: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("evidence_retention", "evidence", "evidence_retention_json"),
    )
    tracking_zones: list[dict[str, Any]] = Field(default_factory=list)
    model_metadata: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("model_metadata", "runtime", "model"),
    )
    stages: list[dict[str, Any]] = Field(
        default_factory=list,
        validation_alias=AliasChoices("stages", "stages_json"),
    )

    def rule_configs(self):
        """Validate recipe rules at the runtime boundary."""
        from crystal_runtime.rules.base import InspectionRuleConfig

        return [InspectionRuleConfig.model_validate(rule) for rule in self.rules]


# Public compatibility aliases for callers using shorter contract names.
HealthMetrics = RuntimeHealth
RuntimeHealthMetrics = RuntimeHealth
RegistrationRequest = RuntimeRegistrationRequest
RegistrationResponse = RuntimeRegistrationResponse
RuntimeEventEnvelope = RuntimeEvent
RuntimeResult = RuntimeEventResult
RecipeContract = ActiveRecipe
ActiveRecipeContract = ActiveRecipe


def _json_value(value: Any) -> Any:
    """Convert Pydantic/enum values to JSON-compatible event data."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    return value
