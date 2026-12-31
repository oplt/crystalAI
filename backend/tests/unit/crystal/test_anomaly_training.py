"""MVTec training retains normal-only fitting and its held-out benchmark."""

import copy
import hashlib
import io
import json
import runpy
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.training import providers, service
from backend.modules.crystal.training.anomaly_runner import verify_package
from backend.modules.crystal.training.dataset_validation import validate_training_snapshot
from backend.modules.crystal.training.schemas import AnomalyEvaluation, TrainingJobCreate
from fastapi import HTTPException
from pydantic import ValidationError


def anomaly_dataset():
    manifest = {
        "task_type": "anomaly",
        "classes": [{"id": 0, "name": "good"}, {"id": 1, "name": "broken"}],
        "items": [],
    }
    objects = {}
    for i, (split, abnormal) in enumerate(
        [
            ("train", False),
            ("validation", False),
            ("validation", False),
            ("test", False),
            ("test", True),
        ]
    ):
        content = f"image-{i}".encode()
        key = f"images/{i}.png"
        objects[key] = content
        manifest["items"].append(
            {
                "storage_key": key,
                "sequence_key": f"run-{i}",
                "split": split,
                "checksum": hashlib.sha256(content).hexdigest(),
                "annotation_format": "anomaly_mask",
                "annotations": [{"class_id": int(abnormal), "is_anomaly": abnormal, "mask": None}],
                "held_out_benchmark": split == "test",
            }
        )
    checksum = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return SimpleNamespace(
        id="dataset-v1",
        status="published",
        manifest_json=manifest,
        checksum=checksum,
        test_count=2,
        validation_count=2,
    ), objects


def anomaly_config():
    return dict(
        base_model="crystal_conv_autoencoder",
        device="cpu",
        epochs=2,
        batch_size=16,
        image_size=64,
        learning_rate=0.001,
        seed=42,
    )


def test_anomaly_config_and_metrics_are_supported():
    request = TrainingJobCreate(dataset_version_id="dataset", name="anomaly", **anomaly_config())
    assert request.base_model == "crystal_conv_autoencoder"
    with pytest.raises(ValidationError):
        AnomalyEvaluation(precision=True, recall=1.0, f1=1.0, accuracy=1.0)


@pytest.mark.asyncio
async def test_mvtec_snapshot_is_accepted_for_training(monkeypatch):
    dataset, _ = anomaly_dataset()
    monkeypatch.setattr(service, "workspace_get", AsyncMock(return_value=dataset))
    assert await service._published_training_dataset(None, dataset.id, 100) is dataset


@pytest.mark.parametrize("problem", ["anomaly_in_train", "test_in_validation", "one_validation"])
def test_anomaly_training_rejects_leakage_and_insufficient_calibration(problem):
    dataset, _ = anomaly_dataset()
    manifest = copy.deepcopy(dataset.manifest_json)
    if problem == "anomaly_in_train":
        manifest["items"][0]["annotations"][0]["is_anomaly"] = True
    elif problem == "test_in_validation":
        manifest["items"][1]["metadata"] = {"source_split": "test"}
    else:
        del manifest["items"][2]
    checksum = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with pytest.raises(ValueError):
        validate_training_snapshot(manifest, checksum)


def test_anomaly_package_contains_verified_native_images_and_runner(monkeypatch, tmp_path):
    dataset, objects = anomaly_dataset()
    stored = {}
    storage = SimpleNamespace(
        download_bytes_sync=objects.__getitem__,
        upload_bytes_sync=lambda **kwargs: stored.update({kwargs["object_key"]: kwargs["body"]}),
    )
    monkeypatch.setattr(providers, "ObjectStorage", lambda: storage)
    result = providers.ExternalTrainingProvider().execute(
        job_id="job", dataset_version=dataset, config=anomaly_config()
    )
    content = stored[result.export_storage_key]
    assert hashlib.sha256(content).hexdigest() == result.export_checksum
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        archive.extractall(tmp_path)
        assert "data.yaml" not in archive.namelist()
        assert json.loads(archive.read("manifest.json")) == dataset.manifest_json
    verify_package(tmp_path)
    (tmp_path / "images/0.png").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        verify_package(tmp_path)


def test_anomaly_import_requires_matching_calibration_metadata():
    dataset, _ = anomaly_dataset()
    job = SimpleNamespace(
        dataset_snapshot_json=dataset.manifest_json,
        config_json=anomaly_config(),
        dataset_version_id=dataset.id,
        dataset_checksum=dataset.checksum,
    )
    with pytest.raises(HTTPException, match="calibration"):
        service.training_inference_metadata(job, None)


@pytest.mark.parametrize("problem", ["wrong_base", "wrong_gate"])
@pytest.mark.asyncio
async def test_anomaly_submission_rejects_incompatible_choices(problem):
    dataset, _ = anomaly_dataset()
    config = anomaly_config()
    if problem == "wrong_base":
        config["base_model"] = "yolo26n.pt"
    elif problem == "wrong_gate":
        config["quality_gates"] = {"map50": 0.8}
    with pytest.raises(HTTPException) as error:
        await service._validate_training_choices(
            None, dataset.manifest_json, config, provider="external", model_id=None
        )
    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_anomaly_submission_accepts_cuda_for_external_training():
    dataset, _ = anomaly_dataset()
    config = anomaly_config()
    config["device"] = "cuda:0"
    await service._validate_training_choices(
        None, dataset.manifest_json, config, provider="external", model_id=None
    )


def test_anomaly_import_accepts_only_matching_calibration_lineage():
    dataset, _ = anomaly_dataset()
    fit = runpy.run_path(
        str(
            Path(__file__).resolve().parents[4]
            / "services/crystal-training/exporters/calibration.py"
        )
    )["fit_normal_calibration"]
    calibration, _ = fit(
        [0.1, 0.2],
        labels=[False, False],
        split="validation",
        dataset_version_id=dataset.id,
        dataset_checksum=dataset.checksum,
        checkpoint_checksum="b" * 64,
        width=64,
        height=64,
        dependency_versions={},
    )
    metadata = {
        "task": "anomaly",
        "signature": {
            "input_name": "image",
            "output_name": "score",
            "input_shape": [1, 3, 64, 64],
            "output_shape": [1, 1],
            "calibration": calibration,
        },
    }
    job = SimpleNamespace(
        dataset_snapshot_json=dataset.manifest_json,
        config_json=anomaly_config(),
        dataset_version_id=dataset.id,
        dataset_checksum=dataset.checksum,
    )
    assert service.training_inference_metadata(job, metadata)["task"] == "anomaly"
    metadata["signature"]["calibration"]["calibration_dataset_checksum"] = "c" * 64
    with pytest.raises(HTTPException, match="calibration"):
        service.training_inference_metadata(job, metadata)


def test_anomaly_package_retains_and_verifies_masks(monkeypatch, tmp_path):
    dataset, objects = anomaly_dataset()
    mask = b"anomaly-mask"
    record = {"storage_key": "masks/broken.png", "checksum": hashlib.sha256(mask).hexdigest()}
    dataset.manifest_json["items"][-1]["annotations"][0]["mask"] = record
    dataset.checksum = hashlib.sha256(
        json.dumps(dataset.manifest_json, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    objects[record["storage_key"]] = mask
    stored = {}
    storage = SimpleNamespace(
        download_bytes_sync=objects.__getitem__,
        upload_bytes_sync=lambda **kwargs: stored.update({kwargs["object_key"]: kwargs["body"]}),
    )
    monkeypatch.setattr(providers, "ObjectStorage", lambda: storage)
    result = providers.ExternalTrainingProvider().execute(
        job_id="job", dataset_version=dataset, config=anomaly_config()
    )
    with zipfile.ZipFile(io.BytesIO(stored[result.export_storage_key])) as archive:
        index = json.loads(archive.read("archive-index.json"))
        assert archive.read(index[record["storage_key"]]) == mask
        archive.extractall(tmp_path)
    verify_package(tmp_path)
