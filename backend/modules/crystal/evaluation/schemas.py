"""Schemas for reproducible, task-distinct Crystal model evaluation reports."""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

TaskType = Literal[
    "detection",
    "classification",
    "anomaly",
    "semantic_segmentation",
    "instance_segmentation",
    "mot_tracking",
]


def _check_unit_float(value: float | None) -> float | None:
    if value is not None and (not math.isfinite(value) or not 0.0 <= value <= 1.0):
        raise ValueError("Metric values must be finite and within [0, 1].")
    return value


class EvaluationArtifactLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_version_id: str = Field(min_length=1, max_length=64)
    model_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    dataset_version_id: str = Field(min_length=1, max_length=64)
    dataset_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    task_type: TaskType
    split: Literal["test"] = "test"
    seed: int = Field(default=42, ge=0, le=2**31 - 1)


class DetectionMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ap50: float = Field(ge=0.0, le=1.0)
    precision: float = Field(ge=0.0, le=1.0)
    recall: float = Field(ge=0.0, le=1.0)
    tp: int = Field(ge=0)
    fp: int = Field(ge=0)
    fn: int = Field(ge=0)


class ClassificationMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accuracy: float = Field(ge=0.0, le=1.0)
    macro_f1: float = Field(ge=0.0, le=1.0)
    sample_count: int = Field(gt=0)


class AnomalyMetrics(BaseModel):
    unavailable_reasons: dict[str, str] = Field(default_factory=dict)
    model_config = ConfigDict(extra="forbid")

    image_auroc: float | None = Field(default=None, ge=0.0, le=1.0)
    image_f1: float | None = Field(default=None, ge=0.0, le=1.0)
    pixel_iou: float | None = Field(default=None, ge=0.0, le=1.0)
    pixel_dice: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("image_auroc", "image_f1", "pixel_iou", "pixel_dice")
    @classmethod
    def _finite(cls, value: float | None) -> float | None:
        return _check_unit_float(value)


class SegmentationMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mean_iou: float = Field(ge=0.0, le=1.0)
    mean_dice: float = Field(ge=0.0, le=1.0)
    pixel_accuracy: float = Field(ge=0.0, le=1.0)


class TrackingMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mota: float = Field(le=1.0)
    id_switches: int = Field(ge=0)
    idf1: float | None = Field(default=None, ge=0.0, le=1.0)
    # Absolute MOT count error: false positives + misses.
    counting_error: int = Field(default=0, ge=0)


class OperationalErrorRates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    false_accept_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    false_reject_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    false_accepts: int = Field(ge=0)
    false_rejects: int = Field(ge=0)
    true_accepts: int = Field(ge=0)
    true_rejects: int = Field(ge=0)


class EvaluationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    link: EvaluationArtifactLink
    evidence_kind: Literal["software_test_fixture", "held_out_evaluation"] = "held_out_evaluation"
    manufacturing_accuracy_proof: Literal[False] = False
    detection: DetectionMetrics | None = None
    classification: ClassificationMetrics | None = None
    anomaly: AnomalyMetrics | None = None
    segmentation: SegmentationMetrics | None = None
    tracking: TrackingMetrics | None = None
    operational: OperationalErrorRates
    report_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    metadata: dict[str, Any] = Field(default_factory=dict)


class PromotionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_held_out: bool = True
    expected_model_checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    expected_dataset_checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    min_detection_ap50: float | None = Field(default=None, ge=0.0, le=1.0)
    min_detection_recall: float | None = Field(default=None, ge=0.0, le=1.0)
    min_classification_accuracy: float | None = Field(default=None, ge=0.0, le=1.0)
    min_anomaly_image_auroc: float | None = Field(default=None, ge=0.0, le=1.0)
    min_anomaly_pixel_dice: float | None = Field(default=None, ge=0.0, le=1.0)
    min_segmentation_iou: float | None = Field(default=None, ge=0.0, le=1.0)
    min_tracking_mota: float | None = Field(default=None, le=1.0)
    max_false_accept_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    max_false_reject_rate: float | None = Field(default=None, ge=0.0, le=1.0)


class PromotionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool
    reasons: list[str] = Field(default_factory=list)


MAX_EVALUATION_INPUT_JSON_BYTES = 2 * 1024 * 1024


class EvaluationJobRequest(BaseModel):
    """Operator-submitted evaluation job bound to artifact and dataset identity."""

    model_config = ConfigDict(extra="forbid")

    link: EvaluationArtifactLink
    inputs: dict[str, Any] = Field(default_factory=dict)
    policy: PromotionPolicy | None = None
    evidence_kind: Literal["software_test_fixture", "held_out_evaluation"] = "held_out_evaluation"

    @field_validator("inputs")
    @classmethod
    def _bounded_inputs(cls, inputs: dict[str, Any]) -> dict[str, Any]:
        encoded = json.dumps(inputs, sort_keys=True, separators=(",", ":"), default=str)
        if len(encoded.encode("utf-8")) > MAX_EVALUATION_INPUT_JSON_BYTES:
            raise ValueError("Evaluation inputs exceed the bounded payload size.")
        return inputs


class EvaluationOutcomeResponse(BaseModel):
    """Evaluation execution result before optional persistence."""

    model_config = ConfigDict(extra="forbid")

    report: EvaluationReport
    promotion: PromotionDecision | None = None


class StoredEvaluationResponse(BaseModel):
    """Recorded evaluation evidence for one model version."""

    model_config = ConfigDict(extra="forbid")

    report: EvaluationReport
    promotion: PromotionDecision | None = None
    recorded_at: datetime


class MetricComparison(BaseModel):
    """Comparison of a metric between a candidate and a parent model."""

    model_config = ConfigDict(extra="forbid")

    metric: str
    candidate_value: float | None = None
    parent_value: float | None = None
    delta: float | None = None
    improved: bool | None = None


class ModelComparisonResponse(BaseModel):
    """Comparison of two model versions on the same evaluation set."""

    model_config = ConfigDict(extra="forbid")

    candidate_version_id: str
    parent_version_id: str
    dataset_version_id: str
    candidate_report: EvaluationReport | None = None
    parent_report: EvaluationReport | None = None
    comparisons: list[MetricComparison] = Field(default_factory=list)
    candidate_promotion: PromotionDecision | None = None
    parent_promotion: PromotionDecision | None = None
