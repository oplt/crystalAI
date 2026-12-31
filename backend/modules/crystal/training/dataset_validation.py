"""Validate immutable dataset snapshots before any training process starts."""

import hashlib
import json
import math
from typing import Any

from backend.modules.crystal.datasets.importers.contracts import (
    ANNOTATION_FORMAT_BY_TASK,
    MIN_ANOMALY_CALIBRATION_IMAGES,
)


def validate_training_snapshot(
    manifest: Any, checksum: str, *, require_training_partitions: bool = True
) -> None:
    if not isinstance(manifest, dict) or not checksum:
        raise ValueError("Dataset snapshot or checksum is missing.")
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(encoded).hexdigest() != checksum:
        raise ValueError("Dataset snapshot checksum mismatch.")
    classes = manifest.get("classes")
    items = manifest.get("items")
    if not isinstance(classes, list) or not classes or not isinstance(items, list) or not items:
        raise ValueError("Dataset snapshot requires classes and images.")
    task_type = manifest.get("task_type", "detection")
    if task_type not in ANNOTATION_FORMAT_BY_TASK:
        raise ValueError(f"Unsupported dataset task_type: {task_type!r}.")
    expected_format = ANNOTATION_FORMAT_BY_TASK[task_type]
    _validate_items(
        items,
        _validate_classes(classes),
        expected_format=expected_format,
        require_training_partitions=require_training_partitions,
    )
    if task_type == "anomaly" and require_training_partitions:
        _validate_anomaly_partitions(items)


def _validate_anomaly_partitions(items: list[dict]) -> None:
    normal_validation = 0
    test_labels = set()
    for item in items:
        annotations = item["annotations"]
        if len(annotations) != 1 or item.get("metadata", {}).get("unlabeled"):
            raise ValueError("Anomaly training requires one explicit image label per image.")
        abnormal = annotations[0]["is_anomaly"]
        if item["split"] in {"train", "validation"}:
            if abnormal or item.get("metadata", {}).get("source_split") == "test":
                raise ValueError(
                    "Anomaly fitting and calibration require normal source training images only."
                )
            normal_validation += int(item["split"] == "validation")
        else:
            test_labels.add(abnormal)
    if normal_validation < MIN_ANOMALY_CALIBRATION_IMAGES:
        raise ValueError("Anomaly calibration requires at least two normal validation images.")
    if test_labels != {False, True}:
        raise ValueError("Anomaly evaluation requires normal and anomalous held-out test images.")


def _validate_classes(classes: list) -> set[int]:
    ids = [
        value
        for entry in classes
        if isinstance(entry, dict)
        for value in [entry.get("id")]
        if type(value) is int
    ]
    if len(ids) != len(classes) or sorted(ids) != list(range(len(ids))):
        raise ValueError("Dataset class IDs must be unique and contiguous from zero.")
    if any(
        not isinstance(entry.get("name"), str) or not entry["name"].strip() for entry in classes
    ):
        raise ValueError("Dataset class names are required.")
    return set(ids)


def _validate_items(  # noqa: C901 - cross-partition invariants are checked in one pass
    items: list,
    class_ids: set[int],
    *,
    expected_format: str = "yolo",
    require_training_partitions: bool = True,
) -> None:
    groups: dict[str, str] = {}
    checksums: dict[str, str] = {}
    counts = dict.fromkeys(("train", "validation", "test"), 0)
    positives = 0
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Dataset image record is invalid.")
        run, split, digest = item.get("sequence_key"), item.get("split"), item.get("checksum")
        if not isinstance(run, str) or not run.strip() or run != run.strip():
            raise ValueError("Every training image requires a production-run key.")
        if split not in counts or not isinstance(digest, str) or not digest:
            raise ValueError("Dataset image split or checksum is invalid.")
        if item.get("held_out_benchmark") and split != "test":
            raise ValueError("Held-out benchmark test labels must never be used for training.")
        if item.get("split_provenance") == "source_test_holdout" and split != "test":
            raise ValueError("Held-out benchmark test labels must never be used for training.")
        if groups.setdefault(run, split) != split or checksums.setdefault(digest, split) != split:
            raise ValueError("Dataset leakage detected across partitions.")
        counts[split] += 1
        actual_format = item.get("annotation_format")
        if actual_format != expected_format or not isinstance(item.get("annotations"), list):
            if expected_format == "yolo":
                raise ValueError("Dataset annotations must use YOLO format.")
            raise ValueError(
                f"Dataset annotations must use '{expected_format}' format, got {actual_format!r}."
            )
        for annotation in item["annotations"]:
            _validate_annotation_for_format(annotation, class_ids, expected_format)
            positives += 1
        if (
            expected_format in {"class_label", "segmentation_mask"}
            and len(item["annotations"]) != 1
        ):
            raise ValueError("Supervised images require exactly one label or mask.")
    if require_training_partitions and (not all(counts.values()) or not positives):
        raise ValueError("Dataset requires non-empty partitions and annotated defects.")


def _validate_annotation_for_format(
    annotation: Any, class_ids: set[int], annotation_format: str
) -> None:
    if not isinstance(annotation, dict):
        raise ValueError("Dataset annotation is invalid.")
    if annotation_format in {"yolo", "mot"}:
        _validate_box_annotation(annotation, class_ids, require_track=annotation_format == "mot")
        return
    if annotation_format == "anomaly_mask":
        class_id = annotation.get("class_id")
        if type(class_id) is not int or class_id not in class_ids:
            raise ValueError("Dataset annotation references an unknown class.")
        if not isinstance(annotation.get("is_anomaly"), bool):
            raise ValueError("Anomaly annotation requires boolean is_anomaly.")
        return
    if annotation_format in {"class_label", "segmentation_mask", "instance_polygon"}:
        class_id = annotation.get("class_id")
        if type(class_id) is not int or class_id not in class_ids:
            raise ValueError("Dataset annotation references an unknown class.")
        if annotation_format == "segmentation_mask":
            mask = annotation.get("mask")
            if (
                not isinstance(mask, dict)
                or not mask.get("checksum")
                or not (mask.get("storage_key") or mask.get("relative_path"))
            ):
                raise ValueError("Segmentation annotation requires a checksummed mask.")
        return
    raise ValueError(f"Unsupported annotation format: {annotation_format!r}.")


def _validate_box_annotation(
    annotation: dict[str, Any], class_ids: set[int], *, require_track: bool = False
) -> None:
    class_id = annotation.get("class_id")
    if type(class_id) is not int or class_id not in class_ids:
        raise ValueError("Dataset annotation references an unknown class.")
    if require_track and (
        type(annotation.get("track_id")) is not int or annotation["track_id"] < 0
    ):
        raise ValueError("MOT annotation requires a non-negative integer track_id.")
    keys = ("x", "y", "width", "height")
    values: list[int | float] = [
        v
        for key in keys
        for v in [annotation.get(key)]
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    ]
    if len(values) != len(keys):
        raise ValueError("Dataset annotation bounds must be finite numbers.")
    x, y, width, height = values
    if not (
        0 < width <= 1
        and 0 < height <= 1
        and x - width / 2 >= 0
        and x + width / 2 <= 1
        and y - height / 2 >= 0
        and y + height / 2 <= 1
    ):
        raise ValueError("Dataset annotation lies outside the image.")
