"""Reproducible evaluation runner and promotion policy enforcement."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.modules.crystal.evaluation.metrics import (
    compute_anomaly_metrics,
    compute_detection_metrics,
    compute_operational_rates,
    compute_segmentation_metrics,
    compute_tracking_metrics,
)
from backend.modules.crystal.evaluation.schemas import (
    EvaluationArtifactLink,
    EvaluationReport,
    PromotionDecision,
    PromotionPolicy,
)


def _hash_report_payload(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def run_evaluation(
    *,
    link: EvaluationArtifactLink,
    inputs: dict[str, Any],
    evidence_kind: str = "held_out_evaluation",
) -> EvaluationReport:
    """Execute deterministic per-task evaluation linked to artifact and dataset checksums."""
    detection = None
    anomaly = None
    segmentation = None
    tracking = None

    if link.task_type == "detection":
        detection = compute_detection_metrics(
            gt_boxes=inputs.get("gt_boxes", []),
            pred_boxes=inputs.get("pred_boxes", []),
            iou_threshold=float(inputs.get("iou_threshold", 0.5)),
        )
    elif link.task_type == "anomaly":
        anomaly = compute_anomaly_metrics(
            image_labels=inputs.get("image_labels", []),
            image_scores=inputs.get("image_scores", []),
            threshold=float(inputs.get("threshold", 0.5)),
            gt_pixel_mask=inputs.get("gt_pixel_mask"),
            pred_pixel_mask=inputs.get("pred_pixel_mask"),
        )
    elif link.task_type in {"semantic_segmentation", "instance_segmentation"}:
        segmentation = compute_segmentation_metrics(
            gt_mask=inputs["gt_mask"],
            pred_mask=inputs["pred_mask"],
        )
    elif link.task_type == "mot_tracking":
        tracking = compute_tracking_metrics(
            gt_matches=int(inputs.get("gt_matches", 0)),
            false_positives=int(inputs.get("false_positives", 0)),
            misses=int(inputs.get("misses", 0)),
            id_switches=int(inputs.get("id_switches", 0)),
            total_gt=int(inputs.get("total_gt", 0)),
            total_pred=int(inputs.get("total_pred", 0)),
        )

    operational = compute_operational_rates(
        ground_truth_pass=inputs.get("ground_truth_pass", []),
        predicted_pass=inputs.get("predicted_pass", []),
    )
    body = {
        "link": link.model_dump(mode="json"),
        "evidence_kind": evidence_kind,
        "manufacturing_accuracy_proof": False,
        "detection": detection.model_dump(mode="json") if detection else None,
        "anomaly": anomaly.model_dump(mode="json") if anomaly else None,
        "segmentation": segmentation.model_dump(mode="json") if segmentation else None,
        "tracking": tracking.model_dump(mode="json") if tracking else None,
        "operational": operational.model_dump(mode="json"),
    }
    report_checksum = _hash_report_payload(body)
    return EvaluationReport(
        **body,
        report_checksum=report_checksum,
        metadata={"note": "Software test fixtures are not manufacturing accuracy proof."},
    )


def _check_threshold(
    reasons: list[str],
    label: str,
    actual: float | None,
    minimum: float | None = None,
    maximum: float | None = None,
) -> None:
    if minimum is not None:
        if actual is None:
            reasons.append(f"Missing required metric '{label}' for promotion policy.")
        elif actual < minimum:
            reasons.append(f"Metric '{label}' ({actual:.4f}) is below minimum {minimum:.4f}.")
    if maximum is not None:
        if actual is None:
            reasons.append(f"Missing required metric '{label}' for promotion policy.")
        elif actual > maximum:
            reasons.append(f"Metric '{label}' ({actual:.4f}) exceeds maximum {maximum:.4f}.")


def evaluate_promotion_policy(
    report: EvaluationReport | None,
    policy: PromotionPolicy,
) -> PromotionDecision:
    """Enforce held-out reproducibility, checksum binding, and metric gates."""
    reasons: list[str] = []
    if report is None:
        return PromotionDecision(
            approved=False,
            reasons=["Held-out evaluation report is required by promotion policy."],
        )
    if policy.require_held_out and report.evidence_kind != "held_out_evaluation":
        reasons.append(
            f"Software test fixture ('{report.evidence_kind}') cannot satisfy "
            "held-out promotion policy."
        )
    if (
        policy.expected_model_checksum
        and report.link.model_checksum != policy.expected_model_checksum
    ):
        reasons.append("Evaluation model checksum does not match candidate artifact.")
    if (
        policy.expected_dataset_checksum
        and report.link.dataset_checksum != policy.expected_dataset_checksum
    ):
        reasons.append("Evaluation dataset checksum does not match pinned dataset version.")

    _check_threshold(
        reasons,
        "detection.ap50",
        report.detection.ap50 if report.detection else None,
        minimum=policy.min_detection_ap50,
    )
    _check_threshold(
        reasons,
        "detection.recall",
        report.detection.recall if report.detection else None,
        minimum=policy.min_detection_recall,
    )
    _check_threshold(
        reasons,
        "anomaly.image_auroc",
        report.anomaly.image_auroc if report.anomaly else None,
        minimum=policy.min_anomaly_image_auroc,
    )
    _check_threshold(
        reasons,
        "anomaly.pixel_dice",
        report.anomaly.pixel_dice if report.anomaly else None,
        minimum=policy.min_anomaly_pixel_dice,
    )
    _check_threshold(
        reasons,
        "segmentation.mean_iou",
        report.segmentation.mean_iou if report.segmentation else None,
        minimum=policy.min_segmentation_iou,
    )
    _check_threshold(
        reasons,
        "tracking.mota",
        report.tracking.mota if report.tracking else None,
        minimum=policy.min_tracking_mota,
    )
    _check_threshold(
        reasons,
        "operational.false_accept_rate",
        report.operational.false_accept_rate,
        maximum=policy.max_false_accept_rate,
    )
    _check_threshold(
        reasons,
        "operational.false_reject_rate",
        report.operational.false_reject_rate,
        maximum=policy.max_false_reject_rate,
    )
    return PromotionDecision(approved=not reasons, reasons=reasons)
