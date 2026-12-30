"""Deterministic per-task evaluation metric calculators."""

from __future__ import annotations

from collections.abc import Sequence

from backend.modules.crystal.evaluation.schemas import (
    AnomalyMetrics,
    ClassificationMetrics,
    DetectionMetrics,
    OperationalErrorRates,
    SegmentationMetrics,
    TrackingMetrics,
)


def box_iou_xywh(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ax1, ay1, ax2, ay2 = ax - aw / 2, ay - ah / 2, ax + aw / 2, ay + ah / 2
    bx1, by1, bx2, by2 = bx - bw / 2, by - bh / 2, bx + bw / 2, by + bh / 2
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0.0 else 0.0


def compute_detection_metrics(
    *,
    gt_boxes: Sequence[dict],
    pred_boxes: Sequence[dict],
    iou_threshold: float = 0.5,
) -> DetectionMetrics:
    """Compute detection precision, recall, and single-threshold AP@IoU."""
    sorted_preds = sorted(pred_boxes, key=lambda item: float(item.get("score", 0.0)), reverse=True)
    matched_gt: set[int] = set()
    tp = 0
    fp = 0
    precisions: list[float] = []
    recalls: list[float] = []
    total_gt = len(gt_boxes)

    for pred in sorted_preds:
        pbox = (float(pred["x"]), float(pred["y"]), float(pred["width"]), float(pred["height"]))
        pcls = pred["class_id"]
        best_idx = -1
        best_iou = iou_threshold
        for idx, gt in enumerate(gt_boxes):
            if idx in matched_gt or gt["class_id"] != pcls:
                continue
            gbox = (float(gt["x"]), float(gt["y"]), float(gt["width"]), float(gt["height"]))
            iou = box_iou_xywh(pbox, gbox)
            if iou >= best_iou:
                best_iou = iou
                best_idx = idx
        if best_idx >= 0:
            matched_gt.add(best_idx)
            tp += 1
        else:
            fp += 1
        precisions.append(tp / (tp + fp))
        recalls.append(tp / total_gt if total_gt else 0.0)

    fn = max(0, total_gt - tp)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / total_gt if total_gt else 0.0
    # Compute 11-point interpolated AP over the sorted PR curve, clamped to [0, 1]
    # because floating-point accumulation of the eleven interpolated maxima can
    # otherwise exceed the unit interval (for example 1.0000000000000002).
    ap = 0.0
    if total_gt and precisions:
        for r_thresh in (i / 10.0 for i in range(11)):
            candidates = [p for p, r in zip(precisions, recalls, strict=True) if r >= r_thresh]
            ap += (max(candidates) if candidates else 0.0) / 11.0
    ap = min(1.0, max(0.0, ap))
    return DetectionMetrics(
        ap50=ap,
        precision=precision,
        recall=recall,
        tp=tp,
        fp=fp,
        fn=fn,
    )


def compute_classification_metrics(
    *, gt_labels: Sequence[int], pred_labels: Sequence[int]
) -> ClassificationMetrics:
    if not gt_labels or len(gt_labels) != len(pred_labels):
        raise ValueError("Classification labels must be non-empty with matching lengths.")
    if any(type(label) is not int or label < 0 for label in (*gt_labels, *pred_labels)):
        raise ValueError("Classification labels must be non-negative integer class IDs.")
    classes = set(gt_labels) | set(pred_labels)
    pairs = list(zip(gt_labels, pred_labels, strict=True))
    f1_scores = []
    for label in classes:
        tp = sum(gt == label and pred == label for gt, pred in pairs)
        fp = sum(gt != label and pred == label for gt, pred in pairs)
        fn = sum(gt == label and pred != label for gt, pred in pairs)
        f1_scores.append(2 * tp / (2 * tp + fp + fn))
    return ClassificationMetrics(
        accuracy=sum(gt == pred for gt, pred in pairs) / len(pairs),
        macro_f1=sum(f1_scores) / len(classes),
        sample_count=len(pairs),
    )


def _binary_auroc(labels: Sequence[int], scores: Sequence[float]) -> float | None:
    positives = [s for y, s in zip(labels, scores, strict=True) if y == 1]
    negatives = [s for y, s in zip(labels, scores, strict=True) if y == 0]
    if not positives or not negatives:
        return None
    wins = 0.0
    for pos in positives:
        for neg in negatives:
            if pos > neg:
                wins += 1.0
            elif pos == neg:
                wins += 0.5
    return wins / (len(positives) * len(negatives))


def _binary_mask_iou_dice(gt_mask: Sequence[int], pred_mask: Sequence[int]) -> tuple[float, float]:
    inter = sum(1 for g, p in zip(gt_mask, pred_mask, strict=True) if g and p)
    union = sum(1 for g, p in zip(gt_mask, pred_mask, strict=True) if g or p)
    gt_sum = sum(1 for g in gt_mask if g)
    pred_sum = sum(1 for p in pred_mask if p)
    iou = inter / union if union else 1.0
    dice = (2.0 * inter) / (gt_sum + pred_sum) if (gt_sum + pred_sum) else 1.0
    return iou, dice


def compute_anomaly_metrics(
    *,
    image_labels: Sequence[int],
    image_scores: Sequence[float],
    threshold: float = 0.5,
    gt_pixel_mask: Sequence[int] | None = None,
    pred_pixel_mask: Sequence[int] | None = None,
) -> AnomalyMetrics:
    auroc = _binary_auroc(image_labels, image_scores)
    tp = sum(
        1 for y, s in zip(image_labels, image_scores, strict=True) if y == 1 and s >= threshold
    )
    fp = sum(
        1 for y, s in zip(image_labels, image_scores, strict=True) if y == 0 and s >= threshold
    )
    fn = sum(1 for y, s in zip(image_labels, image_scores, strict=True) if y == 1 and s < threshold)
    denom = 2 * tp + fp + fn
    f1 = (2.0 * tp) / denom if denom else None
    pixel_iou: float | None = None
    pixel_dice: float | None = None
    if gt_pixel_mask is not None and pred_pixel_mask is not None:
        pixel_iou, pixel_dice = _binary_mask_iou_dice(gt_pixel_mask, pred_pixel_mask)
    unavailable = {}
    if auroc is None:
        unavailable["image_auroc"] = "Both normal and anomalous labels are required."
    if f1 is None:
        unavailable["image_f1"] = "No positive ground truth or predictions are available."
    if pixel_iou is None:
        unavailable["pixel_iou"] = "Defined ground-truth and predicted mask pairs are required."
    if pixel_dice is None:
        unavailable["pixel_dice"] = "Defined ground-truth and predicted mask pairs are required."
    return AnomalyMetrics(
        unavailable_reasons=unavailable,
        image_auroc=auroc,
        image_f1=f1,
        pixel_iou=pixel_iou,
        pixel_dice=pixel_dice,
    )


def compute_segmentation_metrics(
    *,
    gt_mask: Sequence[int],
    pred_mask: Sequence[int],
) -> SegmentationMetrics:
    if len(gt_mask) != len(pred_mask) or not gt_mask:
        raise ValueError("Segmentation masks must be non-empty and have matching lengths.")
    iou, dice = _binary_mask_iou_dice(gt_mask, pred_mask)
    correct = sum(1 for g, p in zip(gt_mask, pred_mask, strict=True) if g == p)
    return SegmentationMetrics(
        mean_iou=iou,
        mean_dice=dice,
        pixel_accuracy=correct / len(gt_mask),
    )


def compute_tracking_metrics(
    *,
    gt_matches: int,
    false_positives: int,
    misses: int,
    id_switches: int,
    total_gt: int,
    total_pred: int = 0,
) -> TrackingMetrics:
    mota = 1.0 - ((misses + false_positives + id_switches) / total_gt) if total_gt > 0 else 0.0
    idf1 = (
        (2.0 * gt_matches) / (total_gt + total_pred)
        if (total_gt + total_pred) > 0 and gt_matches >= 0
        else None
    )
    return TrackingMetrics(
        mota=mota,
        id_switches=id_switches,
        idf1=idf1,
        counting_error=false_positives + misses,
    )


def compute_operational_rates(
    *,
    ground_truth_pass: Sequence[bool],
    predicted_pass: Sequence[bool],
) -> OperationalErrorRates:
    true_accepts = 0
    true_rejects = 0
    false_accepts = 0
    false_rejects = 0
    for gt_ok, pred_ok in zip(ground_truth_pass, predicted_pass, strict=True):
        if gt_ok and pred_ok:
            true_accepts += 1
        elif gt_ok and not pred_ok:
            false_rejects += 1
        elif not gt_ok and pred_ok:
            false_accepts += 1
        else:
            true_rejects += 1
    actual_rejects = true_rejects + false_accepts
    actual_accepts = true_accepts + false_rejects
    far = false_accepts / actual_rejects if actual_rejects > 0 else None
    frr = false_rejects / actual_accepts if actual_accepts > 0 else None
    return OperationalErrorRates(
        false_accept_rate=far,
        false_reject_rate=frr,
        false_accepts=false_accepts,
        false_rejects=false_rejects,
        true_accepts=true_accepts,
        true_rejects=true_rejects,
    )
