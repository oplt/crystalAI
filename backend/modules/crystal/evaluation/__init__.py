"""Reproducible multi-task evaluation reports and promotion policy checks."""

from backend.modules.crystal.evaluation.metrics import (
    compute_anomaly_metrics,
    compute_detection_metrics,
    compute_operational_rates,
    compute_segmentation_metrics,
    compute_tracking_metrics,
)
from backend.modules.crystal.evaluation.schemas import (
    AnomalyMetrics,
    DetectionMetrics,
    EvaluationArtifactLink,
    EvaluationReport,
    OperationalErrorRates,
    PromotionDecision,
    PromotionPolicy,
    SegmentationMetrics,
    TrackingMetrics,
)
from backend.modules.crystal.evaluation.service import (
    evaluate_promotion_policy,
    run_evaluation,
)

__all__ = [
    "AnomalyMetrics",
    "DetectionMetrics",
    "EvaluationArtifactLink",
    "EvaluationReport",
    "OperationalErrorRates",
    "PromotionDecision",
    "PromotionPolicy",
    "SegmentationMetrics",
    "TrackingMetrics",
    "compute_anomaly_metrics",
    "compute_detection_metrics",
    "compute_operational_rates",
    "compute_segmentation_metrics",
    "compute_tracking_metrics",
    "evaluate_promotion_policy",
    "record_model_version_evaluation",
    "require_evaluation_for_approval",
    "run_evaluation",
    "stored_evaluation",
]
