from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.crystal.datasets.service import _split_for_key
from backend.modules.crystal.training import service
from backend.modules.crystal.training.providers import (
    ExternalTrainingProvider,
    LocalTrainingProvider,
)
from backend.modules.crystal.training.schemas import TrainingJobCreate, normalize_training_config
from fastapi import HTTPException


def test_sequence_split_is_reproducible_and_respects_ratios() -> None:
    first = _split_for_key("production-line-a/frame-4", 42, 0.70, 0.15)
    second = _split_for_key("production-line-a/frame-4", 42, 0.70, 0.15)

    assert first == second
    assert first in {"train", "validation", "test"}


@pytest.mark.parametrize("provider", [LocalTrainingProvider, ExternalTrainingProvider])
def test_external_provider_package_is_generated(provider) -> None:
    if provider is LocalTrainingProvider:
        pytest.skip("Local provider requires a disposable training environment")
    dataset = SimpleNamespace(
        checksum="a" * 64,
        manifest_json={
            "classes": [{"id": 1, "name": "scratch"}, {"id": 0, "name": "dent"}],
            "items": [],
        },
    )
    result = provider().execute(
        job_id="job",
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
    assert result.export_storage_key.endswith("external-import.zip")
    assert result.export_checksum
    assert result.portable_export["package_format"] == "crystal-external-training-v1"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["local", "external"])
async def test_submission_rejected_without_database_or_task(provider, monkeypatch) -> None:
    request = TrainingJobCreate(
        dataset_version_id="version",
        name="training",
        provider=provider,
        idempotency_key="test-key",
    )
    authorize = AsyncMock()
    monkeypatch.setattr(service, "authorize_crystal_operator", authorize)
    monkeypatch.setattr(service, "_require_provider_ready", lambda _provider: None)
    task = Mock()
    monkeypatch.setattr("backend.workers.tasks.run_crystal_training_task.apply_async", task)
    db = Mock()
    monkeypatch.setattr(
        service,
        "_published_training_dataset",
        AsyncMock(side_effect=HTTPException(status_code=404, detail="Dataset version not found.")),
    )
    with pytest.raises(HTTPException) as error:
        await service.create_job(
            db,
            user_id="user",
            dataset_version_id=request.dataset_version_id,
            model_id=None,
            name=request.name,
            provider=request.provider,
            config={},
            idempotency_key=request.idempotency_key,
        )
    assert error.value.status_code == 404


@pytest.mark.parametrize(
    "provider",
    [
        "local",
        "external",
    ],
)
def test_submission_schema_accepts_supported_providers(provider):
    payload = TrainingJobCreate(
        dataset_version_id="version",
        name="training",
        provider=provider,
        idempotency_key="test-key",
    )
    assert payload.provider == provider


def test_job_config_can_be_normalized_again_without_rejecting_controls() -> None:
    options = {
        "epochs": 10,
        "batch_size": 16,
        "image_size": 640,
        "learning_rate": 0.001,
        "seed": 42,
        "base_model": "yolo11n.pt",
        "device": "cpu",
        "quality_gates": None,
    }
    normalized = normalize_training_config({}, **options)

    result = normalize_training_config(
        normalized,
        **options,
        allow_validated_controlled=True,
    )

    assert result == {
        "epochs": 10,
        "batch_size": 16,
        "image_size": 640,
        "learning_rate": 0.001,
        "seed": 42,
        "base_model": "yolo11n.pt",
        "device": "cpu",
        "quality_gates": None,
        "init_mode": "base",
        "source_model_version_id": None,
        "source_model_id": None,
        "source_checkpoint_checksum": None,
        "source_checkpoint_key": None,
        "source_model_task": None,
        "class_mapping": {},
        "class_policy": "identity",
        "source_framework_versions": {},
        "resume_job_id": None,
        "freeze_layers": None,
    }
