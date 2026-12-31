"""Anomaly classification & optional mask dataset importer (MVTec-AD folder layout)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.modules.crystal.datasets.importers.contracts import (
    DatasetImportResult,
    ImportConversionReport,
    ImportedItem,
    reserve_anomaly_calibration,
    sha256_bytes,
    split_for_group_key,
)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}


def _is_image(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS


def _find_mask(gt_root: Path, defect_class: str, image_path: Path) -> Path | None:
    class_dir = gt_root / defect_class
    if not class_dir.is_dir():
        return None
    for candidate_name in (
        f"{image_path.stem}_mask.png",
        f"{image_path.stem}.png",
        f"{image_path.stem}_mask{image_path.suffix}",
    ):
        candidate = class_dir / candidate_name
        if candidate.is_file():
            return candidate
    return None


def _collect_split_items(  # noqa: PLR0913
    *,
    root: Path,
    split_dir: Path,
    gt_root: Path,
    source_split: str,
    product_name: str,
    class_to_id: dict[str, int],
    seed: int,
    train_val_split: float,
    warnings: list[str],
) -> list[ImportedItem]:
    items: list[ImportedItem] = []
    if not split_dir.is_dir():
        return items
    for class_dir in sorted(p for p in split_dir.iterdir() if p.is_dir()):
        class_name = class_dir.name
        is_anomaly = class_name.lower() != "good"
        if source_split == "train" and is_anomaly:
            raise ValueError("MVTec source training must contain only normal images.")
        class_id = class_to_id.setdefault(class_name, len(class_to_id))
        for image_path in sorted(p for p in class_dir.iterdir() if _is_image(p)):
            content = image_path.read_bytes()
            checksum = sha256_bytes(content)
            rel_path = image_path.relative_to(root).as_posix()
            group_key = f"{product_name}:{source_split}:{class_name}:{image_path.stem}"
            if source_split == "test":
                assigned_split = "test"
                provenance = "source_test_holdout"
                held_out = True
            else:
                assigned_split = (
                    "train"
                    if split_for_group_key(
                        group_key,
                        seed=seed,
                        train_ratio=train_val_split,
                        validation_ratio=1.0 - train_val_split,
                    )
                    == "train"
                    else "validation"
                )
                provenance = "source_train_group_split"
                held_out = False

            mask_path = _find_mask(gt_root, class_name, image_path) if is_anomaly else None
            mask_info: dict[str, Any] | None = None
            if mask_path is not None:
                mask_bytes = mask_path.read_bytes()
                mask_info = {
                    "relative_path": mask_path.relative_to(root).as_posix(),
                    "checksum": sha256_bytes(mask_bytes),
                    "size_bytes": len(mask_bytes),
                }
            elif is_anomaly and source_split == "test":
                warnings.append(f"Missing anomaly ground-truth mask for {rel_path}")

            items.append(
                ImportedItem(
                    relative_path=rel_path,
                    filename=image_path.name,
                    checksum=checksum,
                    size_bytes=len(content),
                    task_type="anomaly",
                    annotation_format="anomaly_mask",
                    sequence_key=group_key,
                    split=assigned_split,  # type: ignore[arg-type]
                    split_provenance=provenance,
                    annotations=[
                        {
                            "class_id": class_id,
                            "class_name": class_name,
                            "is_anomaly": is_anomaly,
                            "mask": mask_info,
                        }
                    ],
                    metadata={
                        "product_name": product_name,
                        "source_split": source_split,
                        "source_item_id": rel_path,
                        "category": class_name,
                    },
                    held_out_benchmark=held_out,
                )
            )
    return items


def import_anomaly_folder_dataset(
    root: Path,
    *,
    source_name: str,
    license_metadata: dict[str, Any],
    product_name: str | None = None,
    seed: int = 42,
    train_ratio_within_source_train: float = 0.8,
) -> DatasetImportResult:
    """Import an authorized local MVTec-AD-style anomaly folder dataset."""
    if not 0 < train_ratio_within_source_train < 1:
        raise ValueError("Training split ratio must be between zero and one.")
    root = root.resolve()
    if not root.is_dir():
        raise ValueError(f"Anomaly dataset directory does not exist: {root}")
    resolved_product = product_name or root.name
    class_to_id: dict[str, int] = {"good": 0}
    warnings: list[str] = []
    skipped: list[str] = []
    gt_root = root / "ground_truth"

    items: list[ImportedItem] = []
    for source_split in ("train", "test"):
        items.extend(
            _collect_split_items(
                root=root,
                split_dir=root / source_split,
                gt_root=gt_root,
                source_split=source_split,
                product_name=resolved_product,
                class_to_id=class_to_id,
                seed=seed,
                train_val_split=train_ratio_within_source_train,
                warnings=warnings,
            )
        )
    if not items:
        raise ValueError("Anomaly dataset contains no supported images under train/ or test/.")
    items = reserve_anomaly_calibration(items)

    counts = {"train": 0, "validation": 0, "test": 0}
    for item in items:
        counts[item.split] += 1
    classes = [
        {"id": cid, "name": cname, "is_anomaly": cname.lower() != "good"}
        for cname, cid in sorted(class_to_id.items(), key=lambda pair: pair[1])
    ]
    report = ImportConversionReport(
        source_format="mvtec_ad_folder",
        source_name=source_name,
        task_type="anomaly",
        annotation_format="anomaly_mask",
        total_items=len(items),
        counts_by_split=counts,
        skipped_files=skipped,
        warnings=warnings,
    )
    return DatasetImportResult(
        task_type="anomaly",
        annotation_format="anomaly_mask",
        classes=classes,
        items=items,
        source_metadata={"source_name": source_name, "source_root_name": resolved_product},
        license_metadata=dict(license_metadata),
        conversion_report=report,
    )
