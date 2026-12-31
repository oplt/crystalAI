"""Import the official VisA one-class CSV while preserving its held-out test split."""

from __future__ import annotations

import csv
from pathlib import Path

from backend.modules.crystal.datasets.importers.contracts import (
    DatasetImportResult,
    ImportConversionReport,
    ImportedItem,
    reserve_anomaly_calibration,
    sha256_bytes,
    split_for_group_key,
)


def _source_path(root: Path, raw: str) -> Path:
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("VisA CSV path escapes archive root.")
    source = (root / path).resolve()
    if not source.is_relative_to(root) or not source.is_file() or source.is_symlink():
        raise ValueError("VisA CSV references a missing or unsafe file.")
    return source


def _read_items(root: Path, split_file: Path) -> list[ImportedItem]:
    items: list[ImportedItem] = []
    seen: set[str] = set()
    with split_file.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if not rows.fieldnames or not {"object", "split", "label", "image", "mask"}.issubset(
            rows.fieldnames
        ):
            raise ValueError("VisA split CSV has invalid columns.")
        for row in rows:
            category, source_split, label = row["object"], row["split"], row["label"]
            if (
                not category
                or source_split not in {"train", "test"}
                or label not in {"normal", "anomaly"}
            ):
                raise ValueError("VisA CSV contains an invalid category, split or label.")
            anomalous = label == "anomaly"
            if source_split == "train" and anomalous:
                raise ValueError("VisA training split must contain only normal images.")
            image = _source_path(root, row["image"])
            relative = image.relative_to(root).as_posix()
            if relative in seen:
                raise ValueError("VisA CSV repeats an image.")
            seen.add(relative)
            mask = None
            if anomalous:
                if not row["mask"] or row["mask"] == "0":
                    raise ValueError("Anomalous VisA test image requires a mask.")
                mask_path = _source_path(root, row["mask"])
                mask_bytes = mask_path.read_bytes()
                mask = {
                    "relative_path": mask_path.relative_to(root).as_posix(),
                    "checksum": sha256_bytes(mask_bytes),
                    "size_bytes": len(mask_bytes),
                }
            if source_split == "test":
                split, provenance = "test", "source_test_holdout"
            else:
                split = split_for_group_key(
                    relative, seed=42, train_ratio=0.8, validation_ratio=0.2
                )
                # Derive validation solely from official normal training images.
                split = "train" if split == "train" else "validation"
                provenance = "source_train_group_split"
            content = image.read_bytes()
            items.append(
                ImportedItem(
                    relative,
                    image.name,
                    sha256_bytes(content),
                    len(content),
                    "anomaly",
                    "anomaly_mask",
                    f"{category}:{relative}",
                    split,
                    provenance,
                    [
                        {
                            "class_id": int(anomalous),
                            "class_name": label,
                            "is_anomaly": anomalous,
                            "mask": mask,
                        }
                    ],
                    {
                        "product_name": category,
                        "source_split": source_split,
                        "source_item_id": relative,
                    },
                    source_split == "test",
                )
            )
    return items


def import_visa_dataset(root: Path, *, license_metadata: dict) -> DatasetImportResult:
    root = root.resolve()
    split_file = root / "split_csv" / "1cls.csv"
    if not split_file.is_file():
        raise ValueError("VisA archive requires split_csv/1cls.csv.")
    items = reserve_anomaly_calibration(_read_items(root, split_file))
    if not items:
        raise ValueError("VisA CSV contains no images.")
    counts = {
        split: sum(item.split == split for item in items)
        for split in ("train", "validation", "test")
    }
    report = ImportConversionReport(
        "visa_1cls_csv", "uploaded-visa", "anomaly", "anomaly_mask", len(items), counts, [], []
    )
    return DatasetImportResult(
        "anomaly",
        "anomaly_mask",
        [
            {"id": 0, "name": "normal", "is_anomaly": False},
            {"id": 1, "name": "anomaly", "is_anomaly": True},
        ],
        items,
        {"source_format": "visa", "source_split": "1cls"},
        license_metadata,
        report,
    )
