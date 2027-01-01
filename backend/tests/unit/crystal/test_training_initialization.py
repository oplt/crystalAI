"""Server-resolved initialization must never trust client artifact references."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.training import service
from backend.modules.crystal.training.initialization import checkpoint_initialization
from backend.modules.crystal.training.schemas import normalize_training_config
from fastapi import HTTPException


def source():
    model = SimpleNamespace(id="model", name="YOLO26", task_type="object_detection")
    version = SimpleNamespace(
        id="version",
        version="v1",
        model_id=model.id,
        model=model,
        is_inference_only=False,
        status="ready",
        checkpoint_storage_key="managed.pt",
        checkpoint_checksum="a" * 64,
        checkpoint_format="ultralytics.pt",
        checkpoint_metadata_json={
            "family": "yolo26n.pt",
            "class_names": ["defect"],
            "inspection_status": "training_produced",
        },
        metadata_json={},
    )
    return model, version


def test_detection_task_alias_and_explicit_class_mapping():
    model, version = source()
    result = checkpoint_initialization(
        version,
        model,
        {
            "task_type": "detection",
            "classes": [{"id": 0, "name": "defect"}],
        },
    )
    assert result["base_model"] == "yolo26n.pt"
    assert result["class_mapping"] == {"0": 0}


def test_architecture_scale_is_read_from_inspection_instead_of_filename():
    model, version = source()
    version.checkpoint_metadata_json.update(
        family="DetectionModel", architecture="yolo26.yaml", scale="n", filename="unrelated.pt"
    )
    assert checkpoint_initialization(version, model)["base_model"] == "yolo26n.pt"


def test_changed_class_count_records_head_adaptation_without_positional_remapping():
    model, version = source()
    result = checkpoint_initialization(
        version,
        model,
        {
            "task_type": "detection",
            "classes": [{"id": 0, "name": "scratch"}, {"id": 1, "name": "dent"}],
        },
    )
    assert result["class_policy"] == "adapt_detection_head"
    assert result["class_mapping"] == {}


@pytest.mark.parametrize(
    "task,family",
    [
        ("classification", "crystal_classifier"),
        ("segmentation", "crystal_binary_segmenter"),
        ("anomaly", "crystal_conv_autoencoder"),
    ],
)
def test_builtin_state_dictionary_families_have_explicit_initialization(task, family):
    model, version = source()
    model.task_type = task
    version.checkpoint_format = "torch.state_dict"
    version.checkpoint_metadata_json["family"] = family
    assert checkpoint_initialization(version, model)["base_model"] == family


@pytest.mark.parametrize("family", ["efficientad", "patchcore"])
def test_anomalib_families_do_not_silently_refit_when_finetuning_is_requested(family):
    model, version = source()
    model.task_type = "anomaly"
    version.checkpoint_format = "torch.state_dict"
    version.checkpoint_metadata_json["family"] = family
    with pytest.raises(ValueError, match=r"reuse|rebuilding"):
        checkpoint_initialization(version, model)


def test_clients_cannot_supply_managed_checkpoint_locations():
    with pytest.raises(ValueError, match="resolved by the server"):
        normalize_training_config(
            {"source_checkpoint_key": "another-user.pt"},
            epochs=10,
            batch_size=16,
            image_size=640,
            learning_rate=0.001,
            seed=42,
            base_model="yolo26n.pt",
            device="cpu",
            quality_gates=None,
        )


@pytest.mark.parametrize("problem", ["task", "classes", "pending", "onnx", "checksum", "family"])
def test_incompatible_or_uninspected_sources_are_rejected(problem):
    model, version = source()
    manifest = {"task_type": "detection", "classes": [{"id": 0, "name": "defect"}]}
    if problem == "task":
        manifest["task_type"] = "classification"
    elif problem == "classes":
        manifest["classes"][0]["name"] = "different"
    elif problem == "pending":
        version.status = "converting"
    elif problem == "onnx":
        version.is_inference_only = True
    elif problem == "checksum":
        version.checkpoint_checksum = None
    else:
        version.checkpoint_metadata_json["family"] = "unknown.pt"
    with pytest.raises(ValueError):
        checkpoint_initialization(version, model, manifest)


@pytest.mark.asyncio
async def test_resume_cannot_silently_start_a_new_training_run():
    with pytest.raises(HTTPException, match="optimizer"):
        await service._resolve_init_metadata(
            None,
            user_id="user",
            init_mode="resume",
            source_model_version_id=None,
            resume_job_id="job",
            freeze_layers=None,
            dataset_version_id="dataset",
            max_items=100,
        )


@pytest.mark.asyncio
async def test_checkpoint_listing_loads_dataset_once_and_uses_eager_versions(monkeypatch):
    model, version = source()
    model.versions = [version, SimpleNamespace(**{**vars(version), "status": "converting"})]
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    dataset = AsyncMock(
        return_value=SimpleNamespace(
            manifest_json={
                "task_type": "detection",
                "classes": [{"id": 0, "name": "defect"}],
            }
        )
    )
    monkeypatch.setattr(service, "_published_training_dataset", dataset)
    monkeypatch.setattr(service.registry_repository, "list_models", AsyncMock(return_value=[model]))
    result = await service.list_eligible_checkpoints(None, user_id="user", dataset_version_id="ds")
    assert len(result["items"]) == 1
    dataset.assert_awaited_once()


@pytest.mark.asyncio
async def test_checkpoint_listing_authorizes_before_accessing_models(monkeypatch):
    monkeypatch.setattr(
        service,
        "authorize_crystal_operator",
        AsyncMock(side_effect=HTTPException(status_code=403, detail="Editor required")),
    )
    models = AsyncMock()
    monkeypatch.setattr(service.registry_repository, "list_models", models)
    with pytest.raises(HTTPException) as error:
        await service.list_eligible_checkpoints(None, user_id="viewer", dataset_version_id=None)
    assert error.value.status_code == 403
    models.assert_not_awaited()


@pytest.mark.asyncio
async def test_submission_resolves_lineage_and_architecture_from_the_checkpoint(monkeypatch):
    _, version = source()
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service.registry_repository, "get_version", AsyncMock(return_value=version))
    monkeypatch.setattr(
        service,
        "_published_training_dataset",
        AsyncMock(
            return_value=SimpleNamespace(
                manifest_json={"task_type": "detection", "classes": [{"id": 0, "name": "defect"}]}
            )
        ),
    )
    metadata = await service._resolve_init_metadata(
        None,
        user_id="editor",
        init_mode="finetune",
        source_model_version_id=version.id,
        resume_job_id=None,
        freeze_layers=3,
        dataset_version_id="dataset",
        max_items=100,
    )
    assert metadata["source_checkpoint_checksum"] == version.checkpoint_checksum
    assert metadata["source_checkpoint_key"] == version.checkpoint_storage_key
    assert metadata["base_model"] == "yolo26n.pt"
    assert metadata["freeze_layers"] == 3
    assert metadata["class_mapping"] == {"0": 0}
