"""Task-aware training submission, packaging and model registration regressions."""

import hashlib
import io
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.crystal import service as crystal_service
from backend.modules.crystal.schemas import TrainingProviderCapabilityResponse
from backend.modules.crystal.training import providers, service
from backend.modules.crystal.training import router as training_router
from backend.modules.crystal.training.anomaly_runner import verify_package
from backend.modules.crystal.training.dataset_validation import validate_training_snapshot
from fastapi import HTTPException, UploadFile


def anomaly_dataset():
    objects = {f"sample-{i}.png": f"image-{i}".encode() for i in range(5)}
    items = []
    for i, (key, content) in enumerate(objects.items()):
        split = ["train", "validation", "validation", "test", "test"][i]
        items.append(
            {
                "storage_key": key,
                "checksum": hashlib.sha256(content).hexdigest(),
                "sequence_key": f"run-{i}",
                "split": split,
                "annotation_format": "anomaly_mask",
                "annotations": [{"class_id": 0, "is_anomaly": i == 4}],
            }
        )
    manifest = {"task_type": "anomaly", "classes": [{"id": 0, "name": "defect"}], "items": items}
    checksum = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return SimpleNamespace(
        id="dataset",
        status="published",
        manifest_json=manifest,
        checksum=checksum,
        validation_count=2,
        test_count=2,
    ), objects


def anomaly_config():
    return {
        "base_model": "crystal_conv_autoencoder",
        "device": "cpu",
        "image_size": 64,
        "epochs": 2,
        "batch_size": 16,
        "seed": 42,
        "learning_rate": 0.001,
    }


@pytest.mark.asyncio
async def test_anomaly_dataset_can_create_external_job_and_verified_package(monkeypatch, tmp_path):
    dataset, objects = anomaly_dataset()
    uploads = {}
    storage = SimpleNamespace(
        download_bytes_sync=objects.__getitem__,
        upload_bytes_sync=lambda **kwargs: uploads.update({kwargs["object_key"]: kwargs["body"]}),
    )
    monkeypatch.setattr(providers, "ObjectStorage", lambda: storage)
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "workspace_get", AsyncMock(return_value=dataset))
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock()))
    db = Mock(
        scalar=AsyncMock(return_value=None),
        flush=AsyncMock(),
        commit=AsyncMock(),
        refresh=AsyncMock(),
    )
    db.add.side_effect = lambda entity: setattr(entity, "id", "job")
    job = await service.create_job(
        db,
        user_id="user",
        dataset_version_id=dataset.id,
        model_id=None,
        name="Bottle",
        provider="external",
        config=anomaly_config(),
        idempotency_key="request",
    )
    assert job.status == "waiting_import"
    assert job.config_json["base_model"] == "crystal_conv_autoencoder"
    assert job.portable_export_json["task"] == "anomaly"
    with zipfile.ZipFile(io.BytesIO(uploads[job.export_storage_key])) as archive:
        archive.extractall(tmp_path)
    verify_package(tmp_path)
    (tmp_path / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="checksum mismatch"):
        verify_package(tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "task,base",
    [
        ("anomaly", "yolo26n.pt"),
        ("detection", "crystal_conv_autoencoder"),
        ("detection", "efficientad"),
        ("detection", "patchcore"),
    ],
)
async def test_dataset_task_must_match_training_base(task, base):
    config = {**anomaly_config(), "base_model": base}
    with pytest.raises(HTTPException) as error:
        await service._validate_training_choices(
            Mock(), {"task_type": task}, config, provider="external", model_id=None
        )
    assert error.value.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("base", ["efficientad", "patchcore"])
async def test_anomalib_base_is_accepted_for_anomaly_snapshot(base):
    config = {**anomaly_config(), "base_model": base, "image_size": 256}
    await service._validate_training_choices(
        Mock(), {"task_type": "anomaly"}, config, provider="external", model_id=None
    )


@pytest.mark.parametrize(
    "problem", ["abnormal_training", "missing_label", "test_leakage", "only_normal_test"]
)
def test_anomaly_training_rejects_invalid_labels_and_partitions(problem):
    dataset, _ = anomaly_dataset()
    items = dataset.manifest_json["items"]
    if problem == "abnormal_training":
        items[0]["annotations"][0]["is_anomaly"] = True
    elif problem == "missing_label":
        items[0]["annotations"] = []
    elif problem == "test_leakage":
        items[0]["metadata"] = {"source_split": "test"}
    else:
        items[-1]["annotations"][0]["is_anomaly"] = False
    checksum = hashlib.sha256(
        json.dumps(dataset.manifest_json, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with pytest.raises(ValueError):
        validate_training_snapshot(dataset.manifest_json, checksum)


def test_anomaly_registration_requires_calibration_metadata():
    dataset, _ = anomaly_dataset()
    job = SimpleNamespace(
        dataset_snapshot_json=dataset.manifest_json,
        config_json=anomaly_config(),
        dataset_checksum=dataset.checksum,
        dataset_version_id=dataset.id,
    )
    with pytest.raises(HTTPException) as error:
        service.training_inference_metadata(job, None)
    assert error.value.status_code == 422


def test_yolo26_registration_uses_nms_free_outputs():
    job = SimpleNamespace(
        dataset_snapshot_json={"classes": [{"id": 0, "name": "defect"}]},
        config_json={"base_model": "yolo26n.pt", "image_size": 640},
    )
    assert service.training_inference_metadata(job, None)["output_format"] == "nms_free"


def test_training_bases_follow_worker_evidence(monkeypatch):
    monkeypatch.setattr(
        crystal_service,
        "ready_training_workers",
        lambda: [
            {"base_models": ["yolo26n.pt", "crystal_conv_autoencoder"], "devices": ["cpu"]},
        ],
    )
    capabilities = crystal_service.training_provider_capabilities()
    local = TrainingProviderCapabilityResponse.model_validate(
        capabilities["local"], from_attributes=True
    )
    assert local.ready
    assert set(local.base_models) == {"yolo26n.pt", "crystal_conv_autoencoder"}
    assert "yolo26x.pt" in capabilities["external"].base_models
    assert local.devices == ["cpu"]


def test_training_status_recognizes_ready_batch_worker(monkeypatch):
    monkeypatch.setattr(
        crystal_service,
        "ready_training_workers",
        lambda: [
            {"base_models": ["crystal_conv_autoencoder"], "devices": ["cpu"]},
        ],
    )
    capability = crystal_service._training_capability()
    assert capability.state == "available"
    assert capability.providers["local"].ready


def test_local_anomaly_uses_verified_package_and_bounded_subprocess(monkeypatch):
    dataset, objects = anomaly_dataset()
    storage = SimpleNamespace(download_bytes_sync=objects.__getitem__)
    monkeypatch.setattr(providers, "ObjectStorage", lambda: storage)
    monkeypatch.setattr(providers, "_write_snapshot", Mock(side_effect=AssertionError("YOLO only")))

    def start(root, _manifest, _output, _result, config, **_kwargs):
        verify_package(root)
        assert (root / "train_anomaly.py").is_file()
        assert config["base_model"] == "crystal_conv_autoencoder"
        return Mock(pid=4321)

    monkeypatch.setattr(providers, "_start_training", start)
    wait = Mock(return_value=({}, "", ""))
    monkeypatch.setattr(providers, "_wait_training", wait)
    publish = Mock(return_value="export")
    monkeypatch.setattr(providers, "_publish_export", publish)

    def cancel_check():
        return False

    result = providers.LocalTrainingProvider().execute(
        job_id="job",
        dataset_version=dataset,
        config=anomaly_config(),
        cancel_check=cancel_check,
        timeout_seconds=60,
        attempt_count=2,
    )
    assert result == "export"
    assert wait.call_args.args[2:4] == (cancel_check, 60)
    assert wait.call_args.kwargs["max_memory_bytes"] > 0
    assert publish.call_args.kwargs["attempt_count"] == 2


@pytest.mark.asyncio
async def test_import_route_accepts_anomaly_metrics_and_metadata(monkeypatch):
    evaluation = {"precision": 0.9, "recall": 0.8, "f1": 0.85, "accuracy": 0.9}
    metadata = {"task": "anomaly"}
    complete = AsyncMock(return_value="job")
    monkeypatch.setattr(training_router.service, "complete_external_import", complete)
    monkeypatch.setattr(
        training_router.TrainingJobResponse, "model_validate", lambda entity: entity
    )
    await training_router.import_external_training(
        job_id="job",
        dataset_checksum="a" * 64,
        evaluation=json.dumps(evaluation),
        metadata=json.dumps(metadata),
        model_name=None,
        model_id=None,
        version=None,
        file=UploadFile(io.BytesIO(b"onnx"), filename="score.onnx"),
        db=Mock(),
        current_user=SimpleNamespace(id="user"),
    )
    assert complete.call_args.kwargs["evaluation"] == evaluation
    assert complete.call_args.kwargs["metadata_json"] == metadata
