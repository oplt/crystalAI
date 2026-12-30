"""Reproducible evaluation runner and promotion policy enforcement."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select

from backend.core.config import settings
from backend.modules.crystal.datasets.models import CrystalDatasetVersion
from backend.modules.crystal.evaluation.metrics import (
    compute_anomaly_metrics,
    compute_classification_metrics,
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
from backend.modules.crystal.model_registry.models import CrystalModelVersion
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.repository import workspace_get, workspace_select

_RECORDABLE_VERSION_STATUSES = {"ready", "approved"}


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
    classification = None
    anomaly = None
    segmentation = None
    tracking = None

    if link.task_type == "detection":
        detection = compute_detection_metrics(
            gt_boxes=inputs.get("gt_boxes", []),
            pred_boxes=inputs.get("pred_boxes", []),
            iou_threshold=float(inputs.get("iou_threshold", 0.5)),
        )
    elif link.task_type == "classification":
        classification = compute_classification_metrics(
            gt_labels=inputs.get("gt_labels", []),
            pred_labels=inputs.get("pred_labels", []),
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
    if classification is not None:
        body["classification"] = classification.model_dump(mode="json")
    report_checksum = _hash_report_payload(body)
    return EvaluationReport(
        **body,
        report_checksum=report_checksum,
        metadata={
            "note": "Software test fixtures are not manufacturing accuracy proof.",
            "dataset_version_id": link.dataset_version_id,
            "split": link.split,
            "tracking_metrics_supported": ["mota", "idf1", "counting_error"],
            "hota_supported": False,
        },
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
        "classification.accuracy",
        report.classification.accuracy if report.classification else None,
        minimum=policy.min_classification_accuracy,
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


def stored_evaluation(entity: Any) -> tuple[EvaluationReport, PromotionDecision | None] | None:
    """Parse recorded evaluation evidence from a model version's provenance."""
    provenance = getattr(entity, "provenance_json", None)
    if not isinstance(provenance, dict):
        return None
    stored = provenance.get("evaluation")
    if not isinstance(stored, dict) or not isinstance(stored.get("report"), dict):
        return None
    report = EvaluationReport.model_validate(stored["report"])
    promotion = (
        PromotionDecision.model_validate(stored["promotion"])
        if isinstance(stored.get("promotion"), dict)
        else None
    )
    return report, promotion


def evaluation_summary(entity: Any) -> dict[str, str | bool | None]:
    """Project recorded evaluation evidence onto registry API responses."""
    stored = stored_evaluation(entity)
    if stored is None:
        return {
            "evaluation_evidence_kind": None,
            "evaluation_report_checksum": None,
            "evaluation_promotion_approved": None,
        }
    report, promotion = stored
    return {
        "evaluation_evidence_kind": report.evidence_kind,
        "evaluation_report_checksum": report.report_checksum,
        "evaluation_promotion_approved": promotion.approved if promotion else None,
    }


def require_evaluation_for_approval(entity: Any) -> None:
    """Enforce the configured promotion policy before artifact approval."""
    if not settings.CRYSTAL_MODEL_APPROVAL_REQUIRES_EVALUATION:
        return
    reasons: list[str] = []
    stored = stored_evaluation(entity)
    if stored is None:
        reasons.append(
            "Configured promotion policy requires a recorded held-out evaluation before approval."
        )
    else:
        report, promotion = stored
        if report.evidence_kind != "held_out_evaluation":
            reasons.append(
                "Recorded evaluation is a software test fixture and cannot satisfy "
                "held-out promotion policy."
            )
        if report.link.model_checksum != entity.checksum:
            reasons.append("Recorded evaluation is bound to a different artifact checksum.")
        if promotion is None:
            reasons.append("Recorded evaluation has no promotion decision.")
        elif not promotion.approved:
            reasons.append("Recorded evaluation failed the configured promotion policy.")
    if reasons:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=" ".join(reasons))


async def record_model_version_evaluation(
    db,
    *,
    model_version_id: str,
    report: EvaluationReport,
    promotion: PromotionDecision | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Persist artifact- and dataset-linked evaluation evidence on a model version.

    The HTTP path supplies an authenticated operator identity; the trusted
    worker path may omit it. Checksum binding is re-verified server-side so a
    client cannot attach evaluation evidence to a different artifact.
    """
    if user_id is not None:
        await authorize_crystal_operator(db, user_id, editor=True)
    entity = await workspace_get(db, CrystalModelVersion, model_version_id)
    if entity is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Model version not found."
        )
    if entity.status not in _RECORDABLE_VERSION_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evaluation can only be recorded for ready or approved model versions.",
        )
    if report.link.model_checksum != entity.checksum:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evaluation model checksum does not match the model version artifact.",
        )
    link_statement = workspace_select(CrystalDatasetVersion).where(
        CrystalDatasetVersion.id == report.link.dataset_version_id,
        CrystalDatasetVersion.checksum == report.link.dataset_checksum,
    )
    if await db.scalar(select(link_statement.exists())) is not True:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evaluation dataset linkage does not match a pinned dataset version.",
        )
    recorded = {
        "report": report.model_dump(mode="json"),
        "promotion": promotion.model_dump(mode="json") if promotion else None,
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    provenance = dict(entity.provenance_json or {})
    provenance["evaluation"] = recorded
    entity.provenance_json = provenance
    await db.commit()
    await db.refresh(entity)
    return recorded
