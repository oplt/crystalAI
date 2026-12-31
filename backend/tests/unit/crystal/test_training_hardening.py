"""Training boundary, metric, lineage and external-import tests."""

import hashlib
import io
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.crystal.inspections.service import _validated_runtime_metadata
from backend.modules.crystal.model_registry.schemas import (
    parse_model_inference_metadata,
    parse_training_provenance,
)
from backend.modules.crystal.training import providers
from backend.modules.crystal.training import router as training_router
from backend.modules.crystal.training import service as training_service
from backend.modules.crystal.training.external_runner import (
    verify_package,
    write_resolved_data_yaml,
)
from backend.modules.crystal.training.local_trainer import extract_held_out_metrics
from backend.modules.crystal.training.providers import ExternalTrainingProvider
from backend.modules.crystal.training.schemas import (
    HeldOutEvaluation,
    TrainingJobCreate,
    ValidatedTrainingConfig,
)
from fastapi import HTTPException
from pydantic import ValidationError


class _MemoryTrainingStorage:
    def __init__(self, objects=None) -> None:
        self.objects = dict(objects or {})

    def upload_bytes_sync(self, *, object_key, body, content_type):
        assert content_type
        self.objects[object_key] = body

    def download_bytes_sync(self, object_key):
        return self.objects[object_key]


def _install_training_storage(monkeypatch, objects=None) -> _MemoryTrainingStorage:
    storage = _MemoryTrainingStorage(objects)
    monkeypatch.setattr(providers, "ObjectStorage", lambda: storage)
    return storage


def test_nested_config_cannot_override_top_level_limits():
    with pytest.raises(ValidationError, match="cannot override"):
        TrainingJobCreate(
            dataset_version_id="dataset",
            name="training",
            epochs=100,
            config={"epochs": 1},
        )


def test_unknown_and_unapproved_training_options_are_rejected():
    with pytest.raises(ValidationError):
        TrainingJobCreate(
            dataset_version_id="dataset",
            name="training",
            base_model="custom.pt",
        )
    with pytest.raises(ValidationError):
        TrainingJobCreate(
            dataset_version_id="dataset",
            name="training",
            device="cuda:99",
        )
    with pytest.raises(ValidationError):
        TrainingJobCreate(
            dataset_version_id="dataset",
            name="training",
            config={"unknown_option": True},
        )


def test_ultralytics_box_metrics_are_extracted():
    metrics = SimpleNamespace(box=SimpleNamespace(map50=0.81, map=0.72, mp=0.88, mr=0.79))
    assert extract_held_out_metrics(metrics) == {
        "map50": 0.81,
        "map50_95": 0.72,
        "precision": 0.88,
        "recall": 0.79,
    }


def test_results_dict_without_box_metrics_is_rejected():
    metrics = SimpleNamespace(
        results_dict={
            "metrics/mAP50(B)": 0.82,
            "metrics/mAP50-95(B)": 0.71,
            "metrics/precision(B)": 0.87,
            "metrics/recall(B)": 0.78,
        }
    )
    with pytest.raises(RuntimeError, match="incomplete"):
        extract_held_out_metrics(metrics)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -0.1, 1.1])
def test_incomplete_or_nonfinite_metrics_are_rejected(value):
    with pytest.raises(RuntimeError):
        extract_held_out_metrics(
            {
                "box": {
                    "map50": value,
                    "map": 0.7,
                    "mp": 0.8,
                    "mr": 0.75,
                }
            }
        )


def test_training_provenance_is_separate_from_inference_metadata():
    inference = parse_model_inference_metadata(
        {
            "task": "object_detection",
            "input_width": 640,
            "input_height": 640,
            "class_names": ["dent", "scratch"],
        }
    )
    provenance = parse_training_provenance(
        {
            "job_id": "job-1",
            "provider": "local",
            "dataset_version_checksum": "a" * 64,
            "seed": 42,
            "dependency_versions": {"ultralytics": "8.0"},
            "held_out_evaluation": {
                "map50": 0.8,
                "map50_95": 0.7,
                "precision": 0.85,
                "recall": 0.75,
            },
        }
    )
    assert provenance["job_id"] == "job-1"
    assert "training_provenance" not in inference
    assert "dataset_version_checksum" not in inference


def test_worker_rejects_invalid_stored_config():
    with pytest.raises(ValidationError):
        ValidatedTrainingConfig.model_validate(
            {
                "epochs": 0,
                "batch_size": 16,
                "image_size": 640,
                "learning_rate": 0.001,
                "seed": 42,
                "base_model": "yolo11n.pt",
                "device": "cpu",
            }
        )


def test_external_package_is_reproducible_and_has_no_credentials(monkeypatch):
    _install_training_storage(monkeypatch)
    dataset = SimpleNamespace(
        checksum="a" * 64,
        manifest_json={
            "classes": [{"id": 1, "name": "scratch"}, {"id": 0, "name": "dent"}],
            "items": [],
        },
    )
    first = ExternalTrainingProvider().execute(
        job_id="job-1",
        dataset_version=dataset,
        config={
            "seed": 42,
            "epochs": 50,
            "batch_size": 16,
            "image_size": 640,
            "learning_rate": 0.001,
            "device": "cpu",
            "base_model": "yolo11n.pt",
        },
    )
    second = ExternalTrainingProvider().execute(
        job_id="job-1",
        dataset_version=dataset,
        config={
            "seed": 42,
            "epochs": 50,
            "batch_size": 16,
            "image_size": 640,
            "learning_rate": 0.001,
            "device": "cpu",
            "base_model": "yolo11n.pt",
        },
    )
    assert first.export_checksum == second.export_checksum
    assert first.export_storage_key.endswith("external-import.zip")


def test_external_package_contains_ordered_classes_images_and_labels(monkeypatch):
    content = b"training-image"
    key = "dataset/example.jpg"
    storage = _install_training_storage(monkeypatch, {key: content})
    dataset = SimpleNamespace(
        checksum="a" * 64,
        manifest_json={
            "classes": [{"id": 1, "name": "scratch"}, {"id": 0, "name": "dent"}],
            "items": [
                {
                    "storage_key": key,
                    "split": "train",
                    "checksum": hashlib.sha256(content).hexdigest(),
                    "annotations": [
                        {"class_id": 1, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}
                    ],
                }
            ],
        },
    )
    config = {
        "seed": 42,
        "epochs": 50,
        "batch_size": 16,
        "image_size": 640,
        "learning_rate": 0.001,
        "device": "cpu",
        "base_model": "yolo11n.pt",
    }
    result = providers.ExternalTrainingProvider().execute(
        job_id="job-2", dataset_version=dataset, config=config
    )
    package = io.BytesIO(storage.objects[result.export_storage_key])
    with zipfile.ZipFile(package) as archive:
        assert archive.read("dataset/train/images/000000.jpg") == content
        assert archive.read("dataset/train/labels/000000.txt") == b"1 0.5 0.5 0.2 0.2"
        assert json.loads(archive.read("dataset-manifest.json"))["classes"][0]["id"] == 0
        assert "dent" in archive.read("data.yaml").decode()


@pytest.mark.asyncio
async def test_registered_training_artifact_uses_inference_metadata_and_separate_provenance(
    monkeypatch,
):
    model = SimpleNamespace(id="model-1", task_type="object_detection")
    create_version = AsyncMock(return_value=SimpleNamespace(id="version-1"))
    monkeypatch.setattr(
        training_service.registry_repository, "get_model", AsyncMock(return_value=model)
    )
    monkeypatch.setattr(training_service.registry_repository, "create_version", create_version)
    validate_version = AsyncMock(return_value=SimpleNamespace(id="version-1", status="ready"))
    monkeypatch.setattr(
        training_service.registry_service, "validate_model_version", validate_version
    )
    monkeypatch.setattr(training_service, "_attempt_active", AsyncMock(return_value=True))
    claimed = SimpleNamespace(
        id="job-1",
        model_id="model-1",
        provider="local",
        created_by_id="user-1",
        config_json={"image_size": 640},
        seed=42,
    )
    dataset = SimpleNamespace(
        checksum="a" * 64,
        manifest_json={"classes": [{"id": 1, "name": "scratch"}, {"id": 0, "name": "dent"}]},
    )
    result = SimpleNamespace(
        export_storage_key="model.onnx",
        export_checksum="b" * 64,
        portable_export={"dependencies": {"ultralytics": "8.0"}},
    )
    attempt = training_service.training_repository.TrainingAttempt(
        job_id="job-1", lease_owner="worker-a", attempt_count=2
    )
    assert await training_service._register_trained_model(
        Mock(),
        claimed,
        dataset,
        result,
        {"map50": 0.8, "map50_95": 0.7, "precision": 0.85, "recall": 0.75},
        attempt,
    ) == ("model-1", "version-1")
    assert validate_version.call_args.kwargs["commit"] is False
    values = create_version.call_args.kwargs
    assert values["version"] == f"train-{claimed.id[:8]}-a{attempt.attempt_count}"
    assert values["metadata_json"]["class_names"] == ["dent", "scratch"]
    assert values["provenance_json"]["job_id"] == "job-1"
    assert values["provenance_json"]["init_mode"] == "base"
    assert values["provenance_json"]["dataset_version_checksum"] == "a" * 64
    assert "training_provenance" not in values["metadata_json"]
    assert (
        _validated_runtime_metadata(values["metadata_json"], Mock())["task"] == "object_detection"
    )


@pytest.mark.asyncio
async def test_external_import_rejects_mismatched_target_model(monkeypatch):
    monkeypatch.setattr(training_service, "authorize_crystal_operator", AsyncMock())
    job = SimpleNamespace(
        provider="external",
        status="waiting_import",
        model_id="original-model",
        dataset_checksum="a" * 64,
        config_json={
            "epochs": 50,
            "batch_size": 16,
            "image_size": 640,
            "learning_rate": 0.001,
            "seed": 42,
            "base_model": "yolo11n.pt",
            "device": "cpu",
        },
    )
    monkeypatch.setattr(training_service, "workspace_get", AsyncMock(return_value=job))
    with pytest.raises(HTTPException) as error:
        await training_service.complete_external_import(
            Mock(rollback=AsyncMock()),
            user_id="user-1",
            job_id="job-1",
            filename="model.onnx",
            content=b"onnx",
            dataset_checksum="a" * 64,
            evaluation={"map50": 0.8, "map50_95": 0.7, "precision": 0.85, "recall": 0.75},
            model_id="other-model",
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("validation_status", ["ready", "rejected"])
async def test_external_import_requires_validated_matching_artifact(monkeypatch, validation_status):
    monkeypatch.setattr(training_service, "authorize_crystal_operator", AsyncMock())
    config = {
        "epochs": 50,
        "batch_size": 16,
        "image_size": 640,
        "learning_rate": 0.001,
        "seed": 42,
        "base_model": "yolo11n.pt",
        "device": "cpu",
        "quality_gates": {"map50": 0.7},
    }
    job = SimpleNamespace(
        id="job-1",
        name="training",
        provider="external",
        status="waiting_import",
        model_id="model-1",
        dataset_version_id="dataset-1",
        dataset_checksum="a" * 64,
        config_json=config,
        seed=42,
        dependency_versions_json={},
    )
    dataset = SimpleNamespace(
        status="published",
        checksum="a" * 64,
        manifest_json={"classes": [{"id": 1, "name": "scratch"}, {"id": 0, "name": "dent"}]},
    )
    monkeypatch.setattr(training_service, "workspace_get", AsyncMock(side_effect=[job, dataset]))
    monkeypatch.setattr(training_service, "validate_training_snapshot", Mock())
    monkeypatch.setattr(
        training_service.registry_repository,
        "get_model",
        AsyncMock(return_value=SimpleNamespace(id="model-1", task_type="object_detection")),
    )
    upload = AsyncMock(return_value=SimpleNamespace(id="version-1"))
    monkeypatch.setattr(training_service.registry_service, "upload_model_version", upload)
    monkeypatch.setattr(
        training_service.registry_service,
        "validate_model_version",
        AsyncMock(return_value=SimpleNamespace(id="version-1", status=validation_status)),
    )
    db = Mock(execute=AsyncMock(return_value=SimpleNamespace(rowcount=1)))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    kwargs = dict(
        user_id="user-1",
        job_id="job-1",
        filename="model.onnx",
        content=b"onnx",
        dataset_checksum="a" * 64,
        evaluation={"map50": 0.8, "map50_95": 0.7, "precision": 0.85, "recall": 0.75},
    )
    if validation_status == "ready":
        await training_service.complete_external_import(db, **kwargs)
        db.execute.assert_awaited_once()
        assert upload.call_args.kwargs["metadata_json"]["class_names"] == ["dent", "scratch"]
        assert upload.call_args.kwargs["provenance_json"]["job_id"] == "job-1"
        assert upload.call_args.kwargs["commit"] is False
        db.refresh.assert_any_await(job, with_for_update=True)
        db.commit.assert_awaited_once()
    else:
        with pytest.raises(HTTPException, match="failed model validation"):
            await training_service.complete_external_import(db, **kwargs)
        db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_external_package_download_checks_checksum_and_job_access(monkeypatch):
    content = b"package"
    key = "crystal/training/job-1/external-import.zip"
    download = AsyncMock(return_value=content)
    monkeypatch.setattr(
        training_router, "ObjectStorage", lambda: SimpleNamespace(download_bytes=download)
    )
    get_job = AsyncMock(
        return_value=SimpleNamespace(
            export_storage_key=key, export_checksum=hashlib.sha256(content).hexdigest()
        )
    )
    monkeypatch.setattr(training_router.service, "get_job", get_job)
    response = await training_router.download_training_package(
        "job-1", db=Mock(), current_user=SimpleNamespace(id="user-1")
    )
    assert response.body == content
    get_job.assert_awaited_once()


@pytest.mark.parametrize("bad", [None, True, "0.5", float("nan"), float("inf"), -0.01, 1.01])
def test_invalid_actual_box_metrics_are_rejected(bad):
    with pytest.raises(RuntimeError):
        extract_held_out_metrics(
            SimpleNamespace(box=SimpleNamespace(map50=bad, map=0.2, mp=0.3, mr=0.4))
        )


def test_zero_box_metric_survives_and_top_level_metrics_are_ignored():
    result = SimpleNamespace(box=SimpleNamespace(map50=0.0, map=0.25, mp=0.5, mr=0.75), map50=0.99)
    assert extract_held_out_metrics(result) == {
        "map50": 0.0,
        "map50_95": 0.25,
        "precision": 0.5,
        "recall": 0.75,
    }


@pytest.mark.asyncio
async def test_local_submission_starts_dedicated_worker(monkeypatch):
    monkeypatch.setattr(training_service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(
        training_service,
        "_published_training_dataset",
        AsyncMock(return_value=SimpleNamespace(checksum="snapshot", manifest_json={})),
    )
    start_worker = AsyncMock()
    monkeypatch.setattr(training_service, "_start_dedicated_training_worker", start_worker)
    monkeypatch.setattr(
        training_service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock())
    )
    db = Mock(
        scalar=AsyncMock(return_value=None),
        add=Mock(),
        flush=AsyncMock(),
        commit=AsyncMock(),
        refresh=AsyncMock(),
    )
    job = await training_service.create_job(
        db,
        user_id="user",
        dataset_version_id="dataset",
        model_id=None,
        name="local",
        provider="local",
        config={},
        idempotency_key="request",
    )
    assert job.status == "queued"
    start_worker.assert_awaited_once()


def test_external_capability_does_not_depend_on_local_readiness():
    capabilities = training_service.training_provider_capabilities()
    assert not capabilities["local"].ready
    assert capabilities["external"].enabled and capabilities["external"].ready
    assert capabilities["external"].supported_tasks == (
        "object_detection",
        "anomaly",
        "classification",
        "semantic_segmentation",
    )


@pytest.mark.asyncio
async def test_external_creation_exports_without_worker_execution(monkeypatch):
    monkeypatch.setattr(training_service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(
        training_service,
        "_published_training_dataset",
        AsyncMock(return_value=SimpleNamespace(checksum="snapshot", manifest_json={})),
    )
    result = providers.TrainingProviderResult(
        metrics={},
        logs=[],
        portable_export={},
        export_checksum="checksum",
        export_storage_key="package.zip",
    )
    provider = Mock(execute=Mock(return_value=result))
    monkeypatch.setattr(training_service, "get_training_provider", lambda _name: provider)
    execute_job = AsyncMock(side_effect=AssertionError("External job must not execute"))
    monkeypatch.setattr(training_service, "execute_job", execute_job)
    monkeypatch.setattr(
        training_service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock())
    )
    db = Mock(
        scalar=AsyncMock(return_value=None),
        flush=AsyncMock(),
        commit=AsyncMock(),
        refresh=AsyncMock(),
    )
    job = await training_service.create_job(
        db,
        user_id="user",
        dataset_version_id="dataset",
        model_id=None,
        name="external",
        provider="external",
        config={},
        idempotency_key="request",
    )
    assert job.status == "waiting_import"
    assert job.export_storage_key == "package.zip"
    provider.execute.assert_called_once()
    execute_job.assert_not_awaited()


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf")])
def test_external_evaluation_schema_rejects_bad_metrics(bad):
    with pytest.raises(ValidationError):
        HeldOutEvaluation(map50=bad, map50_95=0.1, precision=0.2, recall=0.3)


@pytest.mark.asyncio
async def test_import_failure_rolls_back_and_compensates_staged_artifact(monkeypatch):
    async def fail(_db, *, staged_artifacts, **_kwargs):
        staged_artifacts.append("staged/model.onnx")
        raise HTTPException(status_code=422, detail="invalid ONNX")

    monkeypatch.setattr(training_service, "_complete_external_import", fail)
    cleanup = AsyncMock()
    monkeypatch.setattr(training_service.registry_service, "discard_uncommitted_artifact", cleanup)
    db = Mock(rollback=AsyncMock(), commit=AsyncMock())
    with pytest.raises(HTTPException):
        await training_service.complete_external_import(db)
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()
    cleanup.assert_awaited_once_with("staged/model.onnx")


def test_portable_package_verifies_and_resolves_paths_outside_cwd(tmp_path, monkeypatch):
    storage = _install_training_storage(monkeypatch)
    result = ExternalTrainingProvider().execute(
        job_id="portable",
        dataset_version=SimpleNamespace(
            checksum="a" * 64, manifest_json={"classes": [{"id": 0, "name": "part"}], "items": []}
        ),
        config={
            "epochs": 1,
            "batch_size": 2,
            "image_size": 64,
            "learning_rate": 0.001,
            "seed": 42,
            "base_model": "yolo11n.pt",
            "device": "cpu",
        },
    )
    root = tmp_path / "extracted"
    with zipfile.ZipFile(io.BytesIO(storage.objects[result.export_storage_key])) as archive:
        archive.extractall(root)
    verify_package(root)
    monkeypatch.chdir(tmp_path)
    target = write_resolved_data_yaml(root, tmp_path / "output")
    assert str(root / "dataset") in target.read_text()
    (root / "training_core.py").write_text("modified")
    with pytest.raises(ValueError, match="checksum"):
        verify_package(root)


@pytest.mark.asyncio
async def test_cancelled_import_is_rechecked_under_lock_before_registry_writes(monkeypatch):
    monkeypatch.setattr(training_service, "authorize_crystal_operator", AsyncMock())
    job = SimpleNamespace(
        provider="external",
        status="waiting_import",
        model_id=None,
        dataset_checksum="a" * 64,
        config_json={
            "epochs": 1,
            "batch_size": 2,
            "image_size": 64,
            "learning_rate": 0.001,
            "seed": 42,
            "base_model": "yolo11n.pt",
            "device": "cpu",
        },
    )
    monkeypatch.setattr(training_service, "workspace_get", AsyncMock(return_value=job))

    async def cancel_under_lock(_db, current):
        current.status = "cancelled"

    monkeypatch.setattr(training_service.training_repository, "lock_import_job", cancel_under_lock)
    create = AsyncMock()
    monkeypatch.setattr(training_service.registry_service, "create_model", create)
    db = Mock(rollback=AsyncMock(), commit=AsyncMock())
    with pytest.raises(HTTPException, match="changed during import"):
        await training_service.complete_external_import(
            db,
            user_id="user",
            job_id="job",
            filename="model.onnx",
            content=b"onnx",
            dataset_checksum="a" * 64,
            evaluation={"map50": 0.0, "map50_95": 0.0, "precision": 0.0, "recall": 0.0},
        )
    create.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("same_artifact", [True, False])
async def test_completed_import_retry_reuses_exact_artifact_only(monkeypatch, same_artifact):
    monkeypatch.setattr(training_service, "authorize_crystal_operator", AsyncMock())
    content = b"original-onnx"
    job = SimpleNamespace(
        provider="external",
        status="completed",
        model_id="model",
        model_version_id="version",
        dataset_checksum="a" * 64,
        config_json={
            "epochs": 1,
            "batch_size": 2,
            "image_size": 64,
            "learning_rate": 0.001,
            "seed": 42,
            "base_model": "yolo11n.pt",
            "device": "cpu",
        },
    )
    monkeypatch.setattr(training_service, "workspace_get", AsyncMock(return_value=job))
    monkeypatch.setattr(training_service.training_repository, "lock_import_job", AsyncMock())
    monkeypatch.setattr(
        training_service.registry_repository,
        "get_version",
        AsyncMock(return_value=SimpleNamespace(checksum=hashlib.sha256(content).hexdigest())),
    )
    upload = AsyncMock()
    monkeypatch.setattr(training_service.registry_service, "upload_model_version", upload)
    db = Mock(commit=AsyncMock(), rollback=AsyncMock(), refresh=AsyncMock())
    kwargs = dict(
        user_id="user",
        job_id="job",
        filename="model.onnx",
        content=content if same_artifact else b"other-onnx",
        dataset_checksum="a" * 64,
        evaluation={"map50": 0.0, "map50_95": 0.0, "precision": 0.0, "recall": 0.0},
    )
    if same_artifact:
        assert await training_service.complete_external_import(db, **kwargs) is job
    else:
        with pytest.raises(HTTPException, match="changed during import"):
            await training_service.complete_external_import(db, **kwargs)
    upload.assert_not_awaited()
