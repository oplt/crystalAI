"""Normal-only calibration with explicit dataset lineage and retained raw scores."""

import hashlib
import json
import math
from typing import Literal


def fit_normal_calibration(
    scores: list[float],
    *,
    labels: list[bool],
    split: Literal["validation", "calibration"],
    dataset_version_id: str,
    dataset_checksum: str,
    checkpoint_checksum: str,
    width: int,
    height: int,
    dependency_versions: dict[str, str],
    target_fpr: float = 0.05,
    model_family: str = "crystal_conv_autoencoder",
    aggregation: str = "mean_squared_reconstruction_error",
) -> tuple[dict, dict]:
    if split not in {"validation", "calibration"}:
        raise ValueError("Calibration cannot use test or production data.")
    if (
        len(scores) < 2
        or len(labels) != len(scores)
        or any(label is not False for label in labels)
    ):
        raise ValueError(
            "Normal-only calibration requires at least two labeled normal samples."
        )
    if any(
        type(value) not in (int, float) or not math.isfinite(value) for value in scores
    ):
        raise ValueError("Raw calibration scores must be finite numbers.")
    if type(target_fpr) not in (int, float) or not 0 < target_fpr < 1:
        raise ValueError("Target false-positive rate must be between zero and one.")
    ordered = sorted(scores)
    low, high = float(ordered[0]), float(ordered[-1])
    if not low < high or (
        model_family == "crystal_conv_autoencoder" and not 0 <= low < high <= 1
    ):
        raise ValueError("Calibration range is degenerate.")
    threshold = ordered[math.ceil((1 - target_fpr) * (len(scores) - 1))]
    report = {
        "raw_scores": scores,
        "normal_labels": labels,
        "split": split,
        "dataset_version_id": dataset_version_id,
        "dataset_checksum": dataset_checksum,
        "quantile_method": "higher",
        "raw_threshold": threshold,
        "target_false_positive_rate": target_fpr,
    }
    checksum = hashlib.sha256(
        json.dumps(
            report, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    metadata = {
        "method": "normal_quantile_minmax",
        "raw_score_direction": "higher_is_anomalous",
        "raw_low": low,
        "raw_high": high,
        "threshold_normalized": float((threshold - low) / (high - low)),
        "threshold_selection_method": "normal_only_upper_quantile",
        "target_false_positive_rate": float(target_fpr),
        "calibration_dataset_version_id": dataset_version_id,
        "calibration_dataset_checksum": dataset_checksum,
        "split": split,
        "sample_count": len(scores),
        "aggregation": aggregation,
        "preprocessing": {
            "input_width": width,
            "input_height": height,
            "color_order": "RGB",
            "resize": "stretch",
            "interpolation": "linear",
            "input_range": "0_1",
            "mean": [0.0, 0.0, 0.0],
            "std": [255.0, 255.0, 255.0],
        },
        "model_family": model_family,
        "model_version": "1",
        "dependency_versions": dependency_versions,
        "source_checkpoint_checksum": checkpoint_checksum,
        "calibration_artifact_checksum": checksum,
        "schema_version": 1,
        "normalization_embedded": True,
        "score_semantics": "normalized_anomaly_score",
    }
    return metadata, report
