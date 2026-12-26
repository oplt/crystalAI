"""Pydantic schemas and versioned contracts for Crystal inspections."""

import json
import math
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from backend.modules.crystal.inspections.models import InspectionDecision

MAX_INSPECTION_RULES = 20
MAX_RULES_JSON_BYTES = 16 * 1024

RuleType = Literal[
    "object_presence",
    "object_absence",
    "object_count",
    "confidence_threshold",
    "max_defects",
    "anomaly_threshold",
    "mask_area_limit",
    "dimension_tolerance",
    "text_validation",
]


def validate_rule_configuration(rules: list[dict[str, Any]]) -> None:
    """Bound rule count and the serialized CLI argument before execution."""
    if len(rules) > MAX_INSPECTION_RULES:
        raise ValueError(f"At most {MAX_INSPECTION_RULES} inspection rules are allowed.")
    serialized_size = len(
        json.dumps(rules, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    if serialized_size > MAX_RULES_JSON_BYTES:
        raise ValueError("Inspection rules exceed the serialized size limit.")


class InspectionRuleSchema(BaseModel):
    """Validated, sequential inspection rule configuration."""

    model_config = ConfigDict(extra="forbid")

    rule_type: RuleType = Field(validation_alias=AliasChoices("rule_type", "type"))
    label: str | None = Field(
        default=None,
        max_length=255,
        validation_alias=AliasChoices("label", "class_name"),
    )
    min_confidence: float = Field(default=0.25, ge=0.0, le=1.0)
    expected_count: int | None = Field(default=None, ge=0)
    max_count: int | None = Field(default=None, ge=0)
    decision_on_fail: Literal["FAIL", "REVIEW"] = "FAIL"
    max_anomaly_score: float | None = Field(default=None, ge=0.0)
    max_mask_area_px: float | None = Field(default=None, ge=0.0)
    measurement_name: str | None = Field(default=None, max_length=128)
    nominal: float | None = None
    tolerance: float | None = Field(default=None, ge=0.0)
    expected_text: str | None = Field(default=None, max_length=1024)
    text_pattern: str | None = Field(default=None, max_length=1024)

    @model_validator(mode="after")
    def _validate_rule_requirements(self) -> "InspectionRuleSchema":
        if self.rule_type == "object_count" and self.expected_count is None:
            raise ValueError("object_count rules require expected_count.")
        if self.rule_type == "max_defects" and self.max_count is None:
            raise ValueError("max_defects rules require max_count.")
        return self


class RuntimeDetection(BaseModel):
    """Detection with ``bbox`` restored to original-image pixel xyxy coordinates.

    ``normalized_boxes`` describes raw model output only; the runtime restores
    every public detection to the original image before this contract is sent.
    """

    model_config = ConfigDict(extra="forbid")

    class_id: int = Field(ge=0)
    class_name: str = ""
    label: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: list[float] = Field(min_length=4, max_length=4)
    mask: list[list[float]] | None = None
    anomaly_score: float | None = Field(default=None, ge=0.0)
    heatmap: list[list[float]] | None = None
    area_px: float | None = Field(default=None, ge=0.0)
    measurements: dict[str, float] = Field(default_factory=dict)
    text: str | None = None
    text_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _sync_class_names(self) -> "RuntimeDetection":
        if not all(math.isfinite(value) and value >= 0 for value in self.bbox):
            raise ValueError("Detection coordinates must be finite original-image pixels.")
        if self.bbox[2] <= self.bbox[0] or self.bbox[3] <= self.bbox[1]:
            raise ValueError("Detection boxes must have positive width and height.")
        if self.label and not self.class_name:
            self.class_name = self.label
        elif self.class_name and not self.label:
            self.label = self.class_name
        elif not self.class_name:
            raise ValueError("A detection requires class_name or label.")
        elif self.class_name != self.label:
            raise ValueError("conflicting class_name and label values")
        return self


class RuleResultContract(BaseModel):
    """Outcome of one evaluation rule."""

    model_config = ConfigDict(extra="forbid")

    rule_type: RuleType
    passed: bool
    decision_on_fail: Literal["FAIL", "REVIEW"] = "FAIL"
    message: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class RuleEvaluationContract(BaseModel):
    """Aggregate runtime decision and individual rule outcomes."""

    model_config = ConfigDict(extra="forbid")

    decision: InspectionDecision
    results: list[RuleResultContract] = Field(
        default_factory=list,
        validation_alias=AliasChoices("results", "outcomes"),
    )


class RuntimeInferenceRequest(BaseModel):
    """Explicit versioned request sent to the standalone runtime."""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["1.0"] = "1.0"
    inspection_id: str
    model_version_id: str
    model_version: str
    image_storage_key: str
    image_checksum: str
    image_content_type: str
    model_storage_key: str
    model_checksum: str
    runtime: dict[str, Any] = Field(default_factory=dict)
    rules: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_INSPECTION_RULES)
    stage_manifest: dict[str, Any] | None = None


class RuntimeInferenceResponse(BaseModel):
    """Versioned runtime response with a legacy constructor compatibility path."""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["1.0"] = "1.0"
    inspection_id: str
    model_id: str | None = None
    model_version_id: str = ""
    model_version: str = ""
    detections: list[RuntimeDetection] = Field(default_factory=list)
    inference_latency_ms: float = Field(default=0.0, ge=0)
    runtime_latency_ms: float = Field(default=0.0, ge=0)
    rule_evaluation: RuleEvaluationContract
    error_message: str | None = None
    stage_results: list[dict[str, Any]] = Field(default_factory=list)
    lineage: dict[str, Any] = Field(default_factory=dict)

    def __init__(self, **data: Any) -> None:
        # Older inspection callers constructed this schema with decision and
        # flat latency/rule fields. Translate those values at the boundary.
        if "rule_evaluation" not in data and "decision" in data:
            data["rule_evaluation"] = {
                "decision": data.pop("decision"),
                "results": data.pop("rule_outcomes", []),
            }
            data["inference_latency_ms"] = data.pop(
                "inference_ms", data.get("inference_latency_ms", 0.0)
            )
            data["runtime_latency_ms"] = data.pop("total_ms", data.get("runtime_latency_ms", 0.0))
            data.setdefault("model_version_id", "")
            data.setdefault("model_version", "")
        super().__init__(**data)

    @model_validator(mode="after")
    def _error_requires_error_decision(self) -> "RuntimeInferenceResponse":
        if self.error_message and self.rule_evaluation.decision != InspectionDecision.ERROR:
            raise ValueError("An execution error requires an ERROR decision.")
        return self

    @property
    def decision(self) -> InspectionDecision:
        return self.rule_evaluation.decision

    @property
    def rule_outcomes(self) -> list[dict[str, Any]]:
        return [item.model_dump(mode="json") for item in self.rule_evaluation.results]

    @property
    def inference_ms(self) -> float:
        return self.inference_latency_ms

    @property
    def total_ms(self) -> float:
        return self.runtime_latency_ms


class InspectionEvidence(BaseModel):
    """Evidence metadata exposed by inspection endpoints."""

    storage_key: str
    original_filename: str = "image"
    content_type: str = "application/octet-stream"
    checksum: str
    size_bytes: int = 0


class InspectionStatusResponse(BaseModel):
    """Inspection execution state, kept separate from its decision."""

    id: str
    model_version_id: str
    model_version: str | None = None
    station_id: str | None = None
    recipe_version_id: str | None = None
    deployment_id: str | None = None
    product_id: str | None = None
    batch_id: str | None = None
    industrial_sequence_id: str | None = None
    status: str
    decision: InspectionDecision | None = None
    attempt_count: int = 0
    max_attempts: int = 3
    error_code: str | None = None
    error_message: str | None = None
    inference_latency_ms: float | None = None
    end_to_end_latency_ms: float | None = None
    created_at: datetime
    updated_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    evidence: InspectionEvidence


class InspectionResultResponse(BaseModel):
    """persisted inference output and rule results."""

    inspection_id: str
    decision: InspectionDecision
    detections: list[RuntimeDetection] = Field(default_factory=list)
    rule_results: list[RuleResultContract] = Field(default_factory=list)
    model_version_id: str | None = None
    model_checksum: str | None = None
    calibration_version_id: str | None = None
    calibration_checksum: str | None = None
    stage_results: list[dict[str, Any]] = Field(default_factory=list)
    lineage: dict[str, Any] = Field(default_factory=dict)
    inference_latency_ms: float | None = None
    end_to_end_latency_ms: float | None = None


class InspectionHistoryResponse(BaseModel):
    """Paginated inspection history."""

    items: list[InspectionStatusResponse]
    total: int


class CrystalInspectionResponse(BaseModel):
    """Legacy flat inspection representation retained for old callers."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    model_version_id: str
    idempotency_key: str | None
    image_storage_key: str
    image_checksum: str
    rules_json: list[dict[str, Any]]
    execution_status: str
    decision: str | None
    detections_json: list[dict[str, Any]]
    rule_outcomes_json: list[dict[str, Any]]
    inference_ms: float | None
    total_ms: float | None
    error_message: str | None
    created_by_id: str
    created_at: datetime
    completed_at: datetime | None


def _value(entity: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        value = getattr(entity, name, None)
        if value is not None:
            return value
    return default


def inspection_status_response(entity: Any) -> InspectionStatusResponse:
    """Build the public status representation from old or new entities."""
    return InspectionStatusResponse(
        id=entity.id,
        model_version_id=entity.model_version_id,
        model_version=_value(entity, "model_version"),
        station_id=_value(entity, "station_id"),
        recipe_version_id=_value(entity, "recipe_version_id"),
        deployment_id=_value(entity, "deployment_id"),
        product_id=_value(entity, "product_id"),
        batch_id=_value(entity, "batch_id"),
        industrial_sequence_id=_value(entity, "industrial_sequence_id"),
        status=_value(entity, "status", "execution_status", default="QUEUED"),
        decision=_value(entity, "decision"),
        attempt_count=_value(entity, "attempt_count", default=0) or 0,
        max_attempts=_value(entity, "max_attempts", default=3) or 3,
        error_code=_value(entity, "error_code"),
        error_message=_value(entity, "error_message"),
        inference_latency_ms=_value(entity, "inference_latency_ms", "inference_ms"),
        end_to_end_latency_ms=_value(entity, "end_to_end_latency_ms", "total_ms"),
        created_at=entity.created_at,
        updated_at=_value(entity, "updated_at", "created_at"),
        started_at=_value(entity, "started_at"),
        completed_at=_value(entity, "completed_at"),
        evidence=InspectionEvidence(
            storage_key=entity.image_storage_key,
            original_filename=_value(entity, "original_filename", default="image") or "image",
            content_type=_value(
                entity,
                "image_content_type",
                default="application/octet-stream",
            )
            or "application/octet-stream",
            checksum=entity.image_checksum,
            size_bytes=_value(entity, "image_size_bytes", default=0) or 0,
        ),
    )


def inspection_result_response(
    result: Any, *, inspection_id: str | None = None
) -> InspectionResultResponse:
    """Build the public result representation from a result entity."""
    return InspectionResultResponse(
        inspection_id=_value(result, "inspection_id", default=inspection_id),
        decision=_value(result, "decision"),
        detections=_value(result, "detections_json", default=[]),
        rule_results=_value(result, "rule_results_json", "rule_outcomes_json", default=[]),
        model_version_id=_value(result, "model_version_id"),
        model_checksum=_value(result, "model_checksum"),
        calibration_version_id=_value(result, "calibration_version_id"),
        calibration_checksum=_value(result, "calibration_checksum"),
        stage_results=_value(result, "stage_results_json", default=[]),
        lineage=_value(result, "lineage_json", default={}),
        inference_latency_ms=_value(result, "inference_latency_ms", "inference_ms"),
        end_to_end_latency_ms=_value(result, "end_to_end_latency_ms", "total_ms"),
    )
