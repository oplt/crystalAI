"""Shared contracts and group-safe splitting for Crystal dataset importers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from typing import Any, Literal

DatasetTaskType = Literal[
    "detection",
    "classification",
    "anomaly",
    "semantic_segmentation",
    "instance_segmentation",
    "mot_tracking",
]

AnnotationFormat = Literal[
    "yolo",
    "class_label",
    "anomaly_mask",
    "segmentation_mask",
    "instance_polygon",
    "mot",
]

ANNOTATION_FORMAT_BY_TASK: dict[str, str] = {
    "detection": "yolo",
    "classification": "class_label",
    "anomaly": "anomaly_mask",
    "semantic_segmentation": "segmentation_mask",
    "instance_segmentation": "instance_polygon",
    "mot_tracking": "mot",
}
MIN_ANOMALY_CALIBRATION_IMAGES = 2


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def split_for_group_key(
    group_key: str,
    *,
    seed: int,
    train_ratio: float,
    validation_ratio: float,
) -> Literal["train", "validation", "test"]:
    digest = hashlib.sha256(f"{seed}:{group_key}".encode()).digest()
    value = int.from_bytes(digest[:4], "big") / 2**32
    if value < train_ratio:
        return "train"
    if value < train_ratio + validation_ratio:
        return "validation"
    return "test"


@dataclass(frozen=True)
class ImportedItem:
    relative_path: str
    filename: str
    checksum: str
    size_bytes: int
    task_type: DatasetTaskType
    annotation_format: AnnotationFormat
    sequence_key: str
    split: Literal["train", "validation", "test"]
    split_provenance: str
    annotations: list[dict[str, Any]]
    metadata: dict[str, Any] = field(default_factory=dict)
    held_out_benchmark: bool = False

    def to_manifest_item(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "filename": self.filename,
            "storage_key": self.relative_path,
            "checksum": self.checksum,
            "size_bytes": self.size_bytes,
            "task_type": self.task_type,
            "annotation_format": self.annotation_format,
            "sequence_key": self.sequence_key,
            "split": self.split,
            "split_provenance": self.split_provenance,
            "annotations": self.annotations,
            "metadata": self.metadata,
            "held_out_benchmark": self.held_out_benchmark,
        }


@dataclass(frozen=True)
class ImportConversionReport:
    source_format: str
    source_name: str
    task_type: DatasetTaskType
    annotation_format: AnnotationFormat
    total_items: int
    counts_by_split: dict[str, int]
    skipped_files: list[str]
    warnings: list[str]
    manufacturing_accuracy_proof: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_format": self.source_format,
            "source_name": self.source_name,
            "task_type": self.task_type,
            "annotation_format": self.annotation_format,
            "total_items": self.total_items,
            "counts_by_split": dict(self.counts_by_split),
            "skipped_files": list(self.skipped_files),
            "warnings": list(self.warnings),
            "manufacturing_accuracy_proof": self.manufacturing_accuracy_proof,
        }


@dataclass(frozen=True)
class DatasetImportResult:
    task_type: DatasetTaskType
    annotation_format: AnnotationFormat
    classes: list[dict[str, Any]]
    items: list[ImportedItem]
    source_metadata: dict[str, Any]
    license_metadata: dict[str, Any]
    conversion_report: ImportConversionReport

    def to_manifest(self, *, seed: int = 42) -> dict[str, Any]:
        counts = {"train": 0, "validation": 0, "test": 0}
        splits: dict[str, str] = {}
        content_splits: dict[str, str] = {}
        for item in self.items:
            counts[item.split] = counts.get(item.split, 0) + 1
            if splits.setdefault(item.sequence_key, item.split) != item.split:
                raise ValueError("Source splits conflict within one group")
            if content_splits.setdefault(item.checksum, item.split) != item.split:
                raise ValueError("Duplicate image content crosses source splits")
        return {
            "task_type": self.task_type,
            "format": self.annotation_format,
            "seed": seed,
            "classes": list(self.classes),
            "splits": splits,
            "counts": counts,
            "item_count": len(self.items),
            "source_metadata": dict(self.source_metadata),
            "license_metadata": dict(self.license_metadata),
            "conversion_report": self.conversion_report.to_dict(),
            "manufacturing_accuracy_proof": False,
            "items": [item.to_manifest_item() for item in self.items],
        }


def reserve_anomaly_calibration(items: list[ImportedItem]) -> list[ImportedItem]:
    """Keep enough normal source-training images for fitting and calibration."""
    normal = sorted(
        (
            index
            for index, item in enumerate(items)
            if item.split_provenance == "source_train_group_split"
            and item.metadata.get("source_split") == "train"
            and len(item.annotations) == 1
            and item.annotations[0].get("is_anomaly") is False
        ),
        key=lambda index: items[index].sequence_key,
    )
    if len(normal) < MIN_ANOMALY_CALIBRATION_IMAGES + 1:
        return items
    train = [index for index in normal if items[index].split == "train"]
    validation = [index for index in normal if items[index].split == "validation"]
    assignments: dict[int, Literal["train", "validation"]] = {}
    if not train:
        index = validation.pop()
        assignments[index] = "train"
        train.append(index)
    while len(validation) < MIN_ANOMALY_CALIBRATION_IMAGES:
        index = train.pop()
        assignments[index] = "validation"
        validation.append(index)
    return [
        replace(item, split=assignments[index]) if index in assignments else item
        for index, item in enumerate(items)
    ]


def split_items_by_group(
    items: list[ImportedItem],
    *,
    seed: int = 42,
    train_ratio: float = 0.7,
    validation_ratio: float = 0.15,
) -> list[ImportedItem]:
    """Resolve every source constraint before assigning any group member."""
    if not (
        0 <= train_ratio <= 1 and 0 <= validation_ratio <= 1 and train_ratio + validation_ratio <= 1
    ):
        raise ValueError("Invalid split ratios")
    assignments: dict[str, Literal["train", "validation", "test"]] = {}
    for item in items:
        target = (
            "test"
            if item.held_out_benchmark
            else (
                item.split
                if item.split_provenance in {"source_official", "source_test_holdout"}
                else None
            )
        )
        if target is not None and assignments.setdefault(item.sequence_key, target) != target:
            raise ValueError("Source splits conflict within one group")
    locked = set(assignments)
    for item in items:
        if item.sequence_key not in assignments:
            assignments[item.sequence_key] = split_for_group_key(
                item.sequence_key,
                seed=seed,
                train_ratio=train_ratio,
                validation_ratio=validation_ratio,
            )
    return [
        replace(
            item,
            split=assignments[item.sequence_key],
            split_provenance="inherited_source_group"
            if item.sequence_key in locked
            and not item.held_out_benchmark
            and item.split_provenance not in {"source_official", "source_test_holdout"}
            else item.split_provenance,
        )
        for item in items
    ]
