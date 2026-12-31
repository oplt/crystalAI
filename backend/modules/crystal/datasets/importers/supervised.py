"""Import image-class folders and paired binary segmentation masks."""

from pathlib import Path
from typing import Any, Literal

from backend.modules.crystal.datasets.import_archive import image_dimensions
from backend.modules.crystal.datasets.importers.anomaly import IMAGE_EXTENSIONS
from backend.modules.crystal.datasets.importers.contracts import (
    DatasetImportResult,
    ImportConversionReport,
    ImportedItem,
    sha256_bytes,
)

_SPLITS: dict[str, Literal["train", "validation", "test"]] = {
    "train": "train",
    "val": "validation",
    "validation": "validation",
    "test": "test",
}
_CLASS_IMAGE_DEPTH = 2


def import_supervised_dataset(
    root: Path, *, segmentation: bool, license_metadata: dict
) -> DatasetImportResult:
    """Preserve explicit source partitions and reject ambiguous labels or pairs."""
    split_dirs: list[tuple[Path, Literal["train", "validation", "test"]]] = [
        (root / name, split) for name, split in _SPLITS.items() if (root / name).is_dir()
    ]
    if (root / "val").is_dir() and (root / "validation").is_dir():
        raise ValueError("Use either val/ or validation/, not both.")
    task = "semantic_segmentation" if segmentation else "classification"
    annotation_format = "segmentation_mask" if segmentation else "class_label"
    names = (
        ["background", "defect"]
        if segmentation
        else sorted(
            {
                folder.name
                for directory, _ in split_dirs
                for folder in directory.iterdir()
                if folder.is_dir()
            }
        )
    )
    if not names:
        raise ValueError("Classification folders must contain named classes.")
    classes = [{"id": index, "name": name} for index, name in enumerate(names)]
    items = []
    for directory, split in split_dirs:
        images = directory / "images" if segmentation else directory
        for path in sorted(images.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            label: dict[str, Any] = (
                {"class_id": 1} if segmentation else _class_label(path, directory, names)
            )
            if segmentation:
                mask = directory / "masks" / path.relative_to(images).with_suffix(".png")
                label["mask"] = _mask_reference(mask, root)
            content = path.read_bytes()
            items.append(
                ImportedItem(
                    relative_path=path.relative_to(root).as_posix(),
                    filename=path.name,
                    checksum=sha256_bytes(content),
                    size_bytes=len(content),
                    task_type=task,
                    annotation_format=annotation_format,
                    sequence_key=f"supervised:{path.relative_to(root).as_posix()}",
                    split=split,
                    split_provenance="source_official",
                    annotations=[label],
                    held_out_benchmark=split == "test",
                )
            )
    if not items:
        raise ValueError("Dataset contains no supported images.")
    counts = {
        split: sum(item.split == split for item in items)
        for split in ("train", "validation", "test")
    }
    result = DatasetImportResult(
        task_type=task,
        annotation_format=annotation_format,
        classes=classes,
        items=items,
        source_metadata={"source_name": f"uploaded-{task}"},
        license_metadata=license_metadata,
        conversion_report=ImportConversionReport(
            task, f"uploaded-{task}", task, annotation_format, len(items), counts, [], []
        ),
    )
    result.to_manifest()  # Check group and content leakage before staging any objects.
    return result


def _class_label(path: Path, directory: Path, names: list[str]) -> dict:
    relative = path.relative_to(directory)
    if len(relative.parts) != _CLASS_IMAGE_DEPTH or relative.parts[0] not in names:
        raise ValueError("Classification images require split/class/image layout.")
    return {"class_id": names.index(relative.parts[0])}


def _mask_reference(path: Path, root: Path) -> dict:
    from PIL import Image  # noqa: PLC0415 - optional image dependency

    if not path.is_file():
        raise ValueError("Every segmentation image requires a matching PNG mask.")
    content = path.read_bytes()
    image_dimensions(content)
    with Image.open(path) as image:
        colors = image.getcolors(maxcolors=3)
        if (
            image.mode not in {"1", "L"}
            or colors is None
            or any(value not in {0, 1, 255} for _, value in colors)
        ):
            raise ValueError("Segmentation masks must be binary, using values 0, 1 or 255.")
    return {
        "relative_path": path.relative_to(root).as_posix(),
        "checksum": sha256_bytes(content),
        "size_bytes": len(content),
    }
