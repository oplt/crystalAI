"""Focused contracts for classification and binary-segmentation training paths."""

import hashlib
import json
import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from backend.modules.crystal.training import (
    providers,
    service,
    supervised_package,
    supervised_runner,
)
from backend.modules.crystal.training.schemas import TrainingJobCreate
from fastapi import HTTPException
from pydantic import ValidationError


def _signature(task: str, classes: list[str]) -> dict:
    value = {
        "input_name": "image",
        "output_name": "scores" if task == "classification" else "mask",
        "input_shape": [1, 3, 64, 64],
        "output_shape": [1, len(classes)] if task == "classification" else [1, 1, 64, 64],
        "mean": [0.0, 0.0, 0.0],
        "std": [255.0, 255.0, 255.0],
    }
    if task == "classification":
        value.update(num_classes=len(classes), class_names=classes)
    else:
        value.update(mask_layout="NCHW", mask_threshold=0.5)
    return value


@pytest.mark.parametrize(
    ("task", "base_model", "classes"),
    [
        ("classification", "crystal_classifier", ["good", "defect"]),
        ("semantic_segmentation", "crystal_binary_segmenter", ["background", "defect"]),
    ],
)
def test_supervised_base_models_and_inference_signatures_match_task(task, base_model, classes):
    job = TrainingJobCreate(
        dataset_version_id="dataset-version",
        name="supervised job",
        provider="local",
        base_model=base_model,
        device="cpu",
        image_size=64,
    )
    manifest = {
        "task_type": task,
        "classes": [{"id": index, "name": name} for index, name in enumerate(classes)],
    }
    runtime = service.training_inference_metadata(
        SimpleNamespace(config_json={"image_size": 64}, dataset_snapshot_json=manifest),
        {
            "task": "segmentation" if task == "semantic_segmentation" else task,
            "signature": _signature(
                "classification" if task == "classification" else "segmentation", classes
            ),
        },
        manifest=manifest,
    )

    assert service._training_task(job.base_model) == task
    assert runtime["task"] == ("segmentation" if task == "semantic_segmentation" else task)
    assert runtime["signature"]["input_shape"] == [1, 3, 64, 64]


@pytest.mark.parametrize(
    "values",
    [
        {"provider": "unknown"},
        {"base_model": "not-approved.pt"},
        {"device": "cuda:99"},
    ],
)
def test_training_job_rejects_unapproved_provider_base_model_and_device(values):
    with pytest.raises(ValidationError):
        TrainingJobCreate(dataset_version_id="dataset-version", name="invalid job", **values)


def test_supervised_snapshot_requires_complete_classification_splits_and_binary_labels():
    classification = {
        "classes": [{"id": 0, "name": "good"}, {"id": 1, "name": "defect"}],
        "items": [
            {"split": split, "annotations": [{"class_id": class_id}]}
            for split in ("train", "validation", "test")
            for class_id in (0, 1)
        ],
    }
    service._validate_supervised_snapshot_choices(classification, "classification")
    classification["items"].pop()
    with pytest.raises(HTTPException, match="Every classification class"):
        service._validate_supervised_snapshot_choices(classification, "classification")

    binary = {"classes": [{"id": 0, "name": "background"}, {"id": 1, "name": "defect"}]}
    service._validate_supervised_snapshot_choices(binary, "semantic_segmentation")
    binary["classes"][1]["name"] = "scratch"
    with pytest.raises(HTTPException, match="background and defect"):
        service._validate_supervised_snapshot_choices(binary, "semantic_segmentation")


class _MemoryStorage:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    def download_bytes_sync(self, key: str) -> bytes:
        return self.objects[key]


def _segmentation_snapshot(objects: dict[str, bytes]):
    image = objects["images/item.png"]
    mask = objects["masks/item.png"]
    manifest = {
        "task_type": "semantic_segmentation",
        "classes": [{"id": 0, "name": "background"}, {"id": 1, "name": "defect"}],
        "items": [
            {
                "storage_key": "images/item.png",
                "checksum": hashlib.sha256(image).hexdigest(),
                "split": "train",
                "annotations": [
                    {
                        "class_id": 1,
                        "mask": {
                            "storage_key": "masks/item.png",
                            "checksum": hashlib.sha256(mask).hexdigest(),
                        },
                    }
                ],
            }
        ],
    }
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    return SimpleNamespace(
        id="dataset-version",
        checksum=hashlib.sha256(canonical).hexdigest(),
        manifest_json=manifest,
    )


def test_supervised_package_contains_verified_images_and_masks(tmp_path):
    objects = {"images/item.png": b"image-bytes", "masks/item.png": b"mask-bytes"}
    package = supervised_package.supervised_package(
        _segmentation_snapshot(objects),
        {"base_model": "crystal_binary_segmenter", "device": "cpu", "seed": 7},
        _MemoryStorage(objects),
    )

    with zipfile.ZipFile(BytesIO(package)) as archive:
        checksums = json.loads(archive.read("checksums.json"))
        index = json.loads(archive.read("archive-index.json"))
        assert archive.read(index["images/item.png"]) == objects["images/item.png"]
        assert archive.read(index["masks/item.png"]) == objects["masks/item.png"]
        archive.extractall(tmp_path)
    manifest, options, verified_index = supervised_runner.verify_package(Path(tmp_path))
    assert manifest["task_type"] == "semantic_segmentation"
    assert options["config"]["device"] == "cpu"
    assert verified_index == index
    assert (
        checksums[index["masks/item.png"]] == hashlib.sha256(objects["masks/item.png"]).hexdigest()
    )


@pytest.mark.parametrize("key", ["images/item.png", "masks/item.png"])
def test_supervised_package_rejects_image_or_mask_checksum_mismatch(key):
    objects = {"images/item.png": b"image-bytes", "masks/item.png": b"mask-bytes"}
    objects[key] = b"corrupt-bytes"
    with pytest.raises(ValueError, match="Dataset object checksum mismatch"):
        supervised_package.supervised_package(
            _segmentation_snapshot(
                {"images/item.png": b"image-bytes", "masks/item.png": b"mask-bytes"}
            ),
            {"base_model": "crystal_binary_segmenter", "device": "cpu"},
            _MemoryStorage(objects),
        )


def test_remote_cpu_providers_submit_without_gpu_requirement(monkeypatch):
    result = providers.TrainingProviderResult(
        metrics={"accuracy_claim": "not_measured"},
        logs=[],
        portable_export={"workflow": "external_import", "task": "classification"},
        export_checksum="a" * 64,
        export_storage_key="package.zip",
    )
    monkeypatch.setattr(providers, "_remote_package", lambda *_args: (result, b"zip-package"))
    uploaded: dict[str, bytes] = {}
    monkeypatch.setattr(
        providers,
        "ObjectStorage",
        lambda: SimpleNamespace(
            upload_bytes_sync=lambda **kwargs: uploaded.update(
                {kwargs["object_key"]: kwargs["body"]}
            )
        ),
    )
    config = {"base_model": "crystal_classifier", "device": "cpu"}

    colab = providers.ColabTrainingProvider().execute(
        job_id="job-1", dataset_version=object(), config=config
    )
    notebook = json.loads(uploaded[colab.portable_export["notebook_storage_key"]])
    assert notebook["metadata"]["accelerator"] == "CPU"
    runner_source = "".join(notebook["cells"][2]["source"])
    assert "train_supervised.py" in runner_source
    assert "torch.cuda" not in runner_source

    pushed: dict[str, str] = {}
    kaggle = providers.KaggleTrainingProvider()
    monkeypatch.setattr(
        providers.KaggleTrainingProvider, "_username", classmethod(lambda _cls: "tester")
    )
    monkeypatch.setattr(kaggle, "_wait_dataset_ready", lambda _remote_id: None)

    def fake_cli(*args: str) -> str:
        if args[:2] == ("kernels", "push"):
            kernel_root = Path(args[-1])
            pushed["metadata"] = (kernel_root / "kernel-metadata.json").read_text()
            pushed["script"] = (kernel_root / "train.py").read_text()
        return "submitted"

    monkeypatch.setattr(kaggle, "_cli", fake_cli)
    kaggle.execute(job_id="job-2", dataset_version=object(), config=config)
    assert json.loads(pushed["metadata"])["enable_gpu"] is False
    assert "train_supervised.py" in pushed["script"]
    assert "torch.cuda" not in pushed["script"]


def test_remote_package_rejects_cuda_instead_of_changing_the_requested_device():
    with pytest.raises(ValueError, match="CPU"):
        providers._remote_package(
            "job", object(), {"base_model": "crystal_classifier", "device": "cuda:0"}, 100
        )
