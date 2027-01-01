"""Import common COCO and YOLO detection archives into the managed snapshot contract."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Literal

import yaml

from backend.modules.crystal.datasets.importers.contracts import (
    DatasetImportResult,
    ImportConversionReport,
    ImportedItem,
    sha256_bytes,
)

_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
_BOX_EPSILON = 1e-8
_YOLO_LABEL_FIELDS = 5
_SPLITS: dict[str, Literal["train", "validation", "test"]] = {
    "train": "train",
    "val": "validation",
    "valid": "validation",
    "validation": "validation",
    "test": "test",
}


def _inside(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()) or path.is_symlink():
        raise ValueError("Dataset path escapes the archive root.")
    return resolved


def _names(value: Any) -> list[str]:
    if isinstance(value, dict):
        if sorted(int(key) for key in value) != list(range(len(value))):
            raise ValueError("Class IDs must be contiguous from zero.")
        value = [value[str(i)] if str(i) in value else value[i] for i in range(len(value))]
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(n, str) or not n.strip() for n in value)
    ):
        raise ValueError("Dataset requires nonempty class names.")
    return value


def _box(class_id: int, x: float, y: float, width: float, height: float) -> dict:
    if (
        not all(math.isfinite(v) for v in (x, y, width, height))
        or not 0 < width <= 1
        or not 0 < height <= 1
        or x - width / 2 < -_BOX_EPSILON
        or y - height / 2 < -_BOX_EPSILON
        or x + width / 2 > 1 + _BOX_EPSILON
        or y + height / 2 > 1 + _BOX_EPSILON
    ):
        raise ValueError("Detection box lies outside image bounds.")
    return {"class_id": class_id, "x": x, "y": y, "width": width, "height": height}


def _result(
    root: Path, items: list[ImportedItem], names: list[str], fmt: str, license_metadata: dict
) -> DatasetImportResult:
    if not items:
        raise ValueError("Detection archive contains no images.")
    counts = {
        split: sum(item.split == split for item in items)
        for split in ("train", "validation", "test")
    }
    classes = [{"id": i, "name": name} for i, name in enumerate(names)]
    report = ImportConversionReport(fmt, root.name, "detection", "yolo", len(items), counts, [], [])
    return DatasetImportResult(
        "detection", "yolo", classes, items, {"source_format": fmt}, license_metadata, report
    )


def _item(
    root: Path,
    image: Path,
    split: Literal["train", "validation", "test"],
    annotations: list[dict],
    *,
    width: int | None = None,
    height: int | None = None,
) -> ImportedItem:
    content = _inside(root, image).read_bytes()
    relative = image.relative_to(root).as_posix()
    metadata: dict[str, Any] = {"source_split": split, "source_item_id": relative}
    if width is not None and height is not None:
        metadata.update(width=width, height=height)
    return ImportedItem(
        relative,
        image.name,
        sha256_bytes(content),
        len(content),
        "detection",
        "yolo",
        relative,
        split,
        "source_official",
        annotations,
        metadata,
        split == "test",
    )


def _yolo_labels(path: Path, count: int) -> list[dict]:
    if not path.exists():
        return []
    result = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != _YOLO_LABEL_FIELDS:
            raise ValueError("YOLO labels require class and four box coordinates.")
        class_id = int(parts[0])
        if not 0 <= class_id < count:
            raise ValueError("YOLO label references an unknown class.")
        result.append(_box(class_id, *(float(value) for value in parts[1:])))
    return result


def import_yolo_dataset(root: Path, *, license_metadata: dict) -> DatasetImportResult:
    root = root.resolve()
    data_file = next((p for p in (root / "data.yaml", root / "dataset.yaml") if p.is_file()), None)
    if data_file is None:
        raise ValueError("YOLO archive requires data.yaml or dataset.yaml at its root.")
    config = yaml.safe_load(data_file.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("YOLO dataset configuration is invalid.")
    names = _names(config.get("names"))
    items = []
    for source, split in _SPLITS.items():
        declared = config.get(source)
        if declared is None:
            continue
        if not isinstance(declared, str) or Path(declared).is_absolute():
            raise ValueError("YOLO split path must be relative to archive root.")
        image_dir = _inside(root, root / declared)
        if not image_dir.is_dir() or "images" not in image_dir.parts:
            raise ValueError("YOLO split must point to an images directory.")
        for image in sorted(image_dir.rglob("*")):
            if not image.is_file() or image.suffix.lower() not in _IMAGE_SUFFIXES:
                continue
            parts = list(image.relative_to(root).parts)
            if "images" not in parts:
                raise ValueError("YOLO images must be inside an images directory.")
            parts[parts.index("images")] = "labels"
            label = _inside(root, (root / Path(*parts)).with_suffix(".txt"))
            items.append(_item(root, image, split, _yolo_labels(label, len(names))))
    return _result(root, items, names, "yolo", license_metadata)


def _coco_sources(root: Path) -> list[tuple[Path, Literal["train", "validation", "test"]]]:
    sources = []
    for annotation_file in sorted(root.rglob("*.json")):
        if annotation_file.name != "_annotations.coco.json" and not annotation_file.stem.startswith(
            "instances_"
        ):
            continue
        parent = annotation_file.parent
        source = (
            parent.name
            if parent.name in _SPLITS
            else annotation_file.stem.removeprefix("instances_")
        )
        if source not in _SPLITS:
            continue
        sources.append((_inside(root, annotation_file), _SPLITS[source]))
    if not sources or len({split for _, split in sources}) != len(sources):
        raise ValueError("COCO archive requires one annotation JSON per source split.")
    return sources


def _read_coco_sources(
    root: Path,
) -> tuple[dict[int, str], list[tuple[Path, Literal["train", "validation", "test"], dict]]]:
    category_names: dict[int, str] = {}
    parsed = []
    for path, split in _coco_sources(root):
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("COCO annotation JSON must be an object.")
        categories = {entry["id"]: entry["name"] for entry in document["categories"]}
        if not categories or (category_names and categories != category_names):
            raise ValueError("COCO categories differ across splits.")
        category_names = categories
        parsed.append((path, split, document))
    return category_names, parsed


def import_coco_dataset(root: Path, *, license_metadata: dict) -> DatasetImportResult:
    root = root.resolve()
    category_names, parsed = _read_coco_sources(root)
    ids = sorted(category_names)
    mapping = {source_id: index for index, source_id in enumerate(ids)}
    items = []
    for path, split, document in parsed:
        images = {entry["id"]: entry for entry in document["images"]}
        by_image: dict[int, list[dict]] = {image_id: [] for image_id in images}
        for annotation in document["annotations"]:
            if annotation.get("iscrowd"):
                continue
            image = images[annotation["image_id"]]
            left, top, width, height = (float(value) for value in annotation["bbox"])
            iw, ih = int(image["width"]), int(image["height"])
            if iw <= 0 or ih <= 0 or annotation["category_id"] not in mapping:
                raise ValueError("COCO image or category is invalid.")
            by_image[annotation["image_id"]].append(
                _box(
                    mapping[annotation["category_id"]],
                    (left + width / 2) / iw,
                    (top + height / 2) / ih,
                    width / iw,
                    height / ih,
                )
            )
        for image_id, image in images.items():
            name = Path(image["file_name"])
            if name.is_absolute() or ".." in name.parts:
                raise ValueError("COCO image path escapes archive root.")
            candidates = [path.parent / name, path.parent / "images" / name, root / name]
            image_path = next((candidate for candidate in candidates if candidate.is_file()), None)
            if image_path is None or image_path.suffix.lower() not in _IMAGE_SUFFIXES:
                raise ValueError("COCO image is missing or unsupported.")
            items.append(
                _item(
                    root,
                    image_path,
                    split,
                    by_image[image_id],
                    width=int(image["width"]),
                    height=int(image["height"]),
                )
            )
    return _result(root, items, [category_names[i] for i in ids], "coco", license_metadata)
