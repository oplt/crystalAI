"""Validate immutable dataset snapshots before any training process starts."""

import hashlib
import json
import math
from typing import Any


def validate_training_snapshot(manifest: Any, checksum: str) -> None:
    if not isinstance(manifest, dict) or not checksum:
        raise ValueError("Dataset snapshot or checksum is missing.")
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(encoded).hexdigest() != checksum:
        raise ValueError("Dataset snapshot checksum mismatch.")
    classes = manifest.get("classes")
    items = manifest.get("items")
    if not isinstance(classes, list) or not classes or not isinstance(items, list) or not items:
        raise ValueError("Dataset snapshot requires classes and images.")
    _validate_items(items, _validate_classes(classes))


def _validate_classes(classes: list) -> set[int]:
    ids = [entry.get("id") if isinstance(entry, dict) else None for entry in classes]
    if any(type(value) is not int for value in ids) or sorted(ids) != list(range(len(ids))):
        raise ValueError("Dataset class IDs must be unique and contiguous from zero.")
    if any(
        not isinstance(entry.get("name"), str) or not entry["name"].strip() for entry in classes
    ):
        raise ValueError("Dataset class names are required.")
    return set(ids)


def _validate_items(items: list, class_ids: set[int]) -> None:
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
        if groups.setdefault(run, split) != split or checksums.setdefault(digest, split) != split:
            raise ValueError("Dataset leakage detected across partitions.")
        counts[split] += 1
        if item.get("annotation_format") != "yolo" or not isinstance(item.get("annotations"), list):
            raise ValueError("Dataset annotations must use YOLO format.")
        for annotation in item["annotations"]:
            _validate_annotation(annotation, class_ids)
            positives += 1
    if not all(counts.values()) or not positives:
        raise ValueError("Dataset requires non-empty partitions and annotated defects.")


def _validate_annotation(annotation: Any, class_ids: set[int]) -> None:
    if not isinstance(annotation, dict):
        raise ValueError("Dataset annotation is invalid.")
    class_id = annotation.get("class_id")
    if type(class_id) is not int or class_id not in class_ids:
        raise ValueError("Dataset annotation references an unknown class.")
    values = [annotation.get(key) for key in ("x", "y", "width", "height")]
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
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
