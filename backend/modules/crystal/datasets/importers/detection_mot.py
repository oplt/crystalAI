"""Detection and MOT sequence dataset importer (local MOTChallenge-style layout)."""

from __future__ import annotations

import configparser
import math
from pathlib import Path
from typing import Any, Literal, cast

from backend.modules.crystal.datasets.importers.contracts import (
    DatasetImportResult,
    ImportConversionReport,
    ImportedItem,
    sha256_bytes,
    split_items_by_group,
)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
MOT_MIN_FIELDS = 6
MOT_CONFIDENCE_INDEX = 6
MOT_CLASS_ID_INDEX = 7
MOT_VISIBILITY_INDEX = 8


def _read_seq_dimensions(seq_dir: Path) -> tuple[int, int]:
    ini_path = seq_dir / "seqinfo.ini"
    if not ini_path.is_file():
        raise ValueError(f"Sequence '{seq_dir.name}' is missing seqinfo.ini with image dimensions.")
    parser = configparser.ConfigParser()
    parser.read(ini_path, encoding="utf-8")
    width = parser.getint("Sequence", "imWidth")
    height = parser.getint("Sequence", "imHeight")
    if width <= 0 or height <= 0:
        raise ValueError(f"Sequence '{seq_dir.name}' has invalid image dimensions.")
    return width, height


def _parse_mot_gt(
    gt_path: Path, *, width: int, height: int, warnings: list[str]
) -> dict[int, list[dict[str, Any]]]:
    by_frame: dict[int, list[dict[str, Any]]] = {}
    if not gt_path.is_file():
        warnings.append(f"Missing MOT ground-truth file: {gt_path.name}")
        return by_frame
    for line_no, raw in enumerate(gt_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < MOT_MIN_FIELDS:
            warnings.append(f"Skipping malformed MOT line {line_no} in {gt_path.name}")
            continue
        frame_idx = int(parts[0])
        track_id = int(parts[1])
        left, top, box_w, box_h = (float(parts[i]) for i in range(2, 6))
        confidence = (
            float(parts[MOT_CONFIDENCE_INDEX]) if len(parts) > MOT_CONFIDENCE_INDEX else 1.0
        )
        source_left, source_top = left, top
        left -= 1.0
        top -= 1.0
        class_id = (
            int(parts[MOT_CLASS_ID_INDEX]) - 1
            if len(parts) > MOT_CLASS_ID_INDEX and parts[MOT_CLASS_ID_INDEX]
            else 0
        )
        class_id = max(0, class_id)
        visibility = (
            float(parts[MOT_VISIBILITY_INDEX])
            if len(parts) > MOT_VISIBILITY_INDEX and parts[MOT_VISIBILITY_INDEX]
            else 1.0
        )
        if not all(
            math.isfinite(value) for value in (left, top, box_w, box_h, visibility, confidence)
        ):
            raise ValueError("MOT geometry and confidence must be finite.")
        if not (
            0 <= left < width
            and 0 <= top < height
            and left + box_w <= width
            and top + box_h <= height
            and 0 <= visibility <= 1
        ):
            raise ValueError("MOT geometry is outside the image.")
        if box_w <= 0 or box_h <= 0:
            raise ValueError(f"Non-positive MOT box dimensions at line {line_no} in {gt_path}.")
        cx = (left + box_w / 2.0) / width
        cy = (top + box_h / 2.0) / height
        nw = box_w / width
        nh = box_h / height
        if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0 and 0.0 < nw <= 1.0 and 0.0 < nh <= 1.0):
            raise ValueError(f"MOT box lies outside image bounds at line {line_no} in {gt_path}.")
        by_frame.setdefault(frame_idx, []).append(
            {
                "class_id": class_id,
                "track_id": track_id,
                "frame_index": frame_idx,
                "bbox_px": {"left": left, "top": top, "width": box_w, "height": box_h},
                "x": cx,
                "y": cy,
                "width": nw,
                "height": nh,
                "visibility": visibility,
                "confidence": confidence,
                "ignored": confidence <= 0,
                "source_bbox_px": {"left": source_left, "top": source_top},
                "coordinate_convention": "zero_based_from_mot_one_based",
            }
        )
    return by_frame


def _sequence_directories(root: Path) -> list[Path]:
    seq_dirs = sorted(p for p in root.iterdir() if p.is_dir() and (p / "img1").is_dir())
    if not seq_dirs:
        seq_dirs = sorted(
            p
            for prefix in ("train", "validation", "val", "test")
            if (root / prefix).is_dir()
            for p in (root / prefix).iterdir()
            if p.is_dir() and (p / "img1").is_dir()
        )
    if not seq_dirs:
        raise ValueError("MOT dataset contains no sequence directories with img1/.")

    return seq_dirs


def import_detection_mot_dataset(  # noqa: PLR0913
    root: Path,
    *,
    source_name: str,
    license_metadata: dict[str, Any],
    class_names: list[str] | None = None,
    seed: int = 42,
    train_ratio: float = 0.7,
    validation_ratio: float = 0.15,
    held_out_sequences: set[str] | None = None,
) -> DatasetImportResult:
    """Import an authorized local MOT sequence dataset, splitting strictly by sequence."""
    root = root.resolve()
    if not root.is_dir():
        raise ValueError(f"MOT dataset directory does not exist: {root}")
    held_out = held_out_sequences or set()
    warnings: list[str] = []
    skipped: list[str] = []
    discovered_class_ids: set[int] = set()
    raw_items: list[ImportedItem] = []

    seq_dirs = _sequence_directories(root)

    for seq_dir in seq_dirs:
        seq_name = seq_dir.name
        source_split = seq_dir.parent.name if seq_dir.parent != root else None
        if source_split == "val":
            source_split = "validation"
        width, height = _read_seq_dimensions(seq_dir)
        gt_by_frame = _parse_mot_gt(
            seq_dir / "gt" / "gt.txt", width=width, height=height, warnings=warnings
        )
        is_holdout = seq_name in held_out or source_split == "test"
        img_dir = seq_dir / "img1"
        for image_path in sorted(p for p in img_dir.iterdir() if p.is_file()):
            if image_path.suffix.lower() not in IMAGE_EXTENSIONS:
                skipped.append(image_path.relative_to(root).as_posix())
                continue
            try:
                frame_idx = int(image_path.stem)
            except ValueError:
                skipped.append(image_path.relative_to(root).as_posix())
                continue
            annotations = gt_by_frame.get(frame_idx, [])
            for ann in annotations:
                discovered_class_ids.add(int(ann["class_id"]))
            content = image_path.read_bytes()
            raw_items.append(
                ImportedItem(
                    relative_path=image_path.relative_to(root).as_posix(),
                    filename=image_path.name,
                    checksum=sha256_bytes(content),
                    size_bytes=len(content),
                    task_type="mot_tracking",
                    annotation_format="mot",
                    sequence_key=seq_name,
                    split="test"
                    if is_holdout
                    else (
                        cast(Literal["train", "validation", "test"], source_split)
                        if source_split in {"train", "validation", "test"}
                        else "train"
                    ),
                    split_provenance="source_test_holdout"
                    if is_holdout
                    else "source_official"
                    if source_split
                    else "sequence_group_split",
                    annotations=annotations,
                    metadata={
                        "frame_index": frame_idx,
                        "width": width,
                        "height": height,
                        "source_split": source_split or ("test" if is_holdout else None),
                        "source_item_id": f"{seq_name}/{frame_idx}",
                        "unlabeled": not (seq_dir / "gt" / "gt.txt").is_file(),
                    },
                    held_out_benchmark=is_holdout,
                )
            )

    if not raw_items:
        raise ValueError("MOT dataset contains no valid indexed frames.")

    items = split_items_by_group(
        raw_items,
        seed=seed,
        train_ratio=train_ratio,
        validation_ratio=validation_ratio,
    )
    max_cid = max(discovered_class_ids, default=0)
    resolved_names = class_names or [f"class_{i}" for i in range(max_cid + 1)]
    classes = [{"id": idx, "name": name} for idx, name in enumerate(resolved_names)]
    counts = {"train": 0, "validation": 0, "test": 0}
    for item in items:
        counts[item.split] += 1
    report = ImportConversionReport(
        source_format="mot_sequence",
        source_name=source_name,
        task_type="mot_tracking",
        annotation_format="mot",
        total_items=len(items),
        counts_by_split=counts,
        skipped_files=skipped,
        warnings=warnings,
    )
    return DatasetImportResult(
        task_type="mot_tracking",
        annotation_format="mot",
        classes=classes,
        items=items,
        source_metadata={"source_name": source_name, "sequence_count": len(seq_dirs)},
        license_metadata=dict(license_metadata),
        conversion_report=report,
    )
