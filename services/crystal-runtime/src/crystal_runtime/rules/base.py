"""Base contracts and protocols for Crystal inspection rules."""

from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import AliasChoices, BaseModel, Field, model_validator

from crystal_runtime.contracts import Detection


class InspectionDecision(StrEnum):
    """Final inspection outcome."""

    PASS = "PASS"
    FAIL = "FAIL"
    REVIEW = "REVIEW"
    ERROR = "ERROR"


class RuleType(StrEnum):
    """Supported inspection rule types."""

    OBJECT_PRESENCE = "object_presence"
    OBJECT_ABSENCE = "object_absence"
    OBJECT_COUNT = "object_count"
    CONFIDENCE_THRESHOLD = "confidence_threshold"
    MAX_DEFECTS = "max_defects"
    ANOMALY_THRESHOLD = "anomaly_threshold"
    MASK_AREA_LIMIT = "mask_area_limit"
    DIMENSION_TOLERANCE = "dimension_tolerance"
    TEXT_VALIDATION = "text_validation"


class RuleOutcome(BaseModel):
    """Result of evaluating a single inspection rule."""

    rule_type: RuleType
    passed: bool
    decision_on_fail: Literal["FAIL", "REVIEW"] = "FAIL"
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class InspectionRuleConfig(BaseModel):
    """Validated configuration for a single inspection rule."""

    rule_type: RuleType = Field(validation_alias=AliasChoices("rule_type", "type"))
    label: str | None = Field(
        default=None,
        validation_alias=AliasChoices("label", "class_name"),
    )
    min_confidence: float = Field(default=0.25, ge=0.0, le=1.0)
    expected_count: int | None = Field(default=None, ge=0)
    max_count: int | None = Field(default=None, ge=0)
    decision_on_fail: Literal["FAIL", "REVIEW"] = "FAIL"
    max_anomaly_score: float | None = Field(default=None, ge=0.0)
    max_mask_area_px: float | None = Field(default=None, ge=0.0)
    measurement_name: str | None = None
    nominal: float | None = None
    tolerance: float | None = Field(default=None, ge=0.0)
    expected_text: str | None = None
    text_pattern: str | None = None

    @model_validator(mode="after")
    def _validate_count_requirements(self) -> "InspectionRuleConfig":
        if self.rule_type == RuleType.OBJECT_COUNT and self.expected_count is None:
            raise ValueError("object_count rules require expected_count.")
        if self.rule_type == RuleType.MAX_DEFECTS and self.max_count is None:
            raise ValueError("max_defects rules require max_count.")
        return self


@runtime_checkable
class InspectionRule(Protocol):
    """Protocol for an executable inspection rule."""

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        """Evaluate detections against this rule."""
        ...
