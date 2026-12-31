"""Supervised native imports preserve labels, managed masks and held-out splits."""

import hashlib
import io
import json
import zipfile

import pytest
from backend.modules.crystal.datasets.import_service import parse_archive
from backend.modules.crystal.training.dataset_validation import validate_training_snapshot
from PIL import Image


def archive(
    *, segmentation=False, missing_mask=False, multiclass=False, repeat_name=False, leak=False
):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as source:
        for index, split in enumerate(("train", "val", "test")):
            name = "same" if repeat_name or leak else f"image-{index}"
            for class_index, folder in enumerate(
                ["images"] if segmentation else ["defect", "good"]
            ):
                image = io.BytesIO()
                shade = 0 if leak and class_index == 0 else index * 50
                Image.new("RGB", (4, 4), (shade, class_index * 20, 40)).save(image, format="PNG")
                source.writestr(f"{split}/{folder}/{name}.png", image.getvalue())
            if segmentation and not missing_mask:
                mask = io.BytesIO()
                Image.new("L", (4, 4), 2 if multiclass else 255).save(mask, format="PNG")
                source.writestr(f"{split}/masks/{name}.png", mask.getvalue())
    return output.getvalue()


@pytest.mark.parametrize("segmentation", [False, True])
def test_native_supervised_import_is_a_trainable_snapshot(tmp_path, segmentation):
    result = parse_archive(
        archive(segmentation=segmentation),
        tmp_path,
        "segmentation" if segmentation else "classification",
        {"license": "fixture"},
    )
    manifest = result.to_manifest()
    checksum = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    validate_training_snapshot(manifest, checksum)
    count = 1 if segmentation else 2
    assert manifest["counts"] == {"train": count, "validation": count, "test": count}
    assert result.items[-1].held_out_benchmark
    assert result.items[0].annotations[0]["class_id"] == int(segmentation)
    if segmentation:
        assert result.items[0].annotations[0]["mask"]["checksum"]


@pytest.mark.parametrize("kwargs", [{"missing_mask": True}, {"multiclass": True}, {"leak": True}])
def test_segmentation_rejects_missing_invalid_or_leaking_labels(tmp_path, kwargs):
    with pytest.raises(ValueError):
        parse_archive(archive(segmentation=True, **kwargs), tmp_path, "segmentation", {})


@pytest.mark.parametrize("segmentation", [False, True])
def test_repeated_filenames_are_distinct_images_when_contents_differ(tmp_path, segmentation):
    result = parse_archive(
        archive(segmentation=segmentation, repeat_name=True),
        tmp_path,
        "segmentation" if segmentation else "classification",
        {},
    )
    assert result.to_manifest()["counts"] == {
        "train": 1 if segmentation else 2,
        "validation": 1 if segmentation else 2,
        "test": 1 if segmentation else 2,
    }


def test_classification_rejects_content_leakage(tmp_path):
    with pytest.raises(ValueError, match="content"):
        parse_archive(archive(leak=True), tmp_path, "classification", {})
