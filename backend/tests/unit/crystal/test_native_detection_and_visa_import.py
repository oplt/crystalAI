"""Representative native import and malformed-label boundaries."""

import csv
import io
import json

import pytest
from backend.modules.crystal.datasets.importers.detection_native import (
    import_coco_dataset,
    import_yolo_dataset,
)
from backend.modules.crystal.datasets.importers.visa import import_visa_dataset
from PIL import Image


def _image(path, shade=100):
    path.parent.mkdir(parents=True, exist_ok=True)
    output = io.BytesIO()
    Image.new("RGB", (10, 10), (shade, 10, 10)).save(output, format="PNG")
    path.write_bytes(output.getvalue())


def test_yolo_import_preserves_splits_and_boxes(tmp_path):
    (tmp_path / "data.yaml").write_text(
        "names: [defect]\ntrain: images/train\nval: images/val\ntest: images/test\n"
    )
    for shade, split in enumerate(("train", "val", "test"), start=1):
        _image(tmp_path / "images" / split / "image.png", shade)
        label = tmp_path / "labels" / split / "image.txt"
        label.parent.mkdir(parents=True)
        label.write_text("0 0.5 0.5 0.4 0.4\n")
    result = import_yolo_dataset(tmp_path, license_metadata={})
    manifest = result.to_manifest()
    assert manifest["counts"] == {"train": 1, "validation": 1, "test": 1}
    assert manifest["items"][-1]["held_out_benchmark"] is True
    assert manifest["items"][0]["annotations"][0]["width"] == 0.4


def test_yolo_import_accepts_background_images_without_label_files(tmp_path):
    (tmp_path / "data.yaml").write_text("names: [defect]\ntrain: images/train\n")
    _image(tmp_path / "images/train/background.png")
    manifest = import_yolo_dataset(tmp_path, license_metadata={}).to_manifest()
    assert manifest["items"][0]["annotations"] == []


def test_yolo_rejects_out_of_bounds_boxes(tmp_path):
    (tmp_path / "data.yaml").write_text("names: [defect]\ntrain: images/train\n")
    _image(tmp_path / "images/train/image.png")
    label = tmp_path / "labels/train/image.txt"
    label.parent.mkdir(parents=True)
    label.write_text("0 0.9 0.5 0.4 0.4\n")
    with pytest.raises(ValueError, match="bounds"):
        import_yolo_dataset(tmp_path, license_metadata={})


def test_coco_import_maps_category_ids_and_checks_geometry(tmp_path):
    for shade, split in enumerate(("train", "valid", "test"), start=1):
        folder = tmp_path / split
        _image(folder / "image.png", shade)
        (folder / "_annotations.coco.json").write_text(
            json.dumps(
                {
                    "categories": [{"id": 9, "name": "defect"}],
                    "images": [{"id": 1, "file_name": "image.png", "width": 10, "height": 10}],
                    "annotations": [{"image_id": 1, "category_id": 9, "bbox": [2, 2, 4, 4]}],
                }
            )
        )
    manifest = import_coco_dataset(tmp_path, license_metadata={}).to_manifest()
    assert manifest["counts"] == {"train": 1, "validation": 1, "test": 1}
    assert manifest["classes"] == [{"id": 0, "name": "defect"}]
    assert manifest["items"][0]["annotations"] == [
        {"class_id": 0, "x": 0.4, "y": 0.4, "width": 0.4, "height": 0.4}
    ]


def test_visa_preserves_official_test_and_mask(tmp_path):
    for shade, name in enumerate(("normal", "anomaly", "mask"), start=1):
        _image(tmp_path / "candle" / f"{name}.png", shade)
    path = tmp_path / "split_csv" / "1cls.csv"
    path.parent.mkdir()
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("object", "split", "label", "image", "mask"))
        writer.writerow(("candle", "train", "normal", "candle/normal.png", ""))
        writer.writerow(("candle", "test", "anomaly", "candle/anomaly.png", "candle/mask.png"))
    manifest = import_visa_dataset(tmp_path, license_metadata={}).to_manifest()
    test = next(item for item in manifest["items"] if item["split"] == "test")
    assert test["held_out_benchmark"] is True
    assert test["annotations"][0]["mask"]["checksum"]


def test_visa_import_reserves_normal_calibration_images(tmp_path):
    path = tmp_path / "split_csv" / "1cls.csv"
    path.parent.mkdir()
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("object", "split", "label", "image", "mask"))
        for index in range(3):
            name = f"normal-{index}.png"
            _image(tmp_path / "candle" / name, index)
            writer.writerow(("candle", "train", "normal", f"candle/{name}", ""))
    manifest = import_visa_dataset(tmp_path, license_metadata={}).to_manifest()
    assert manifest["counts"]["validation"] == 2
    assert manifest["counts"]["train"] == 1
