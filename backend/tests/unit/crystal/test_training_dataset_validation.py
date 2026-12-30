"""Training snapshots must keep production runs and annotations valid."""

import copy
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.training import service
from backend.modules.crystal.training.dataset_validation import validate_training_snapshot
from fastapi import HTTPException


def manifest():
    return {
        "classes": [{"id": 0, "name": "defect"}],
        "items": [
            {
                "sequence_key": f"run-{split}",
                "split": split,
                "checksum": f"image-{split}",
                "annotation_format": "yolo",
                "annotations": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
            }
            for split in ("train", "validation", "test")
        ],
    }


def checksum(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def test_valid_grouped_snapshot():
    value = manifest()
    validate_training_snapshot(value, checksum(value))


@pytest.mark.parametrize(
    "problem",
    ["missing_run", "run_leak", "image_leak", "unknown_class", "out_of_bounds", "no_defects"],
)
def test_rejects_unsafe_snapshot(problem):
    value = copy.deepcopy(manifest())
    if problem == "missing_run":
        value["items"][0]["sequence_key"] = None
    elif problem == "run_leak":
        value["items"][1]["sequence_key"] = value["items"][0]["sequence_key"]
    elif problem == "image_leak":
        value["items"][1]["checksum"] = value["items"][0]["checksum"]
    elif problem == "unknown_class":
        value["items"][0]["annotations"][0]["class_id"] = 1
    elif problem == "out_of_bounds":
        value["items"][0]["annotations"][0]["x"] = 0.01
    else:
        for item in value["items"]:
            item["annotations"] = []
    with pytest.raises(ValueError):
        validate_training_snapshot(value, checksum(value))


def test_rejects_modified_manifest():
    with pytest.raises(ValueError, match="checksum mismatch"):
        validate_training_snapshot(manifest(), "not-the-checksum")


@pytest.mark.asyncio
async def test_training_submission_rejects_missing_run_before_creating_job(monkeypatch):
    value = manifest()
    value["items"][0]["sequence_key"] = None
    version = SimpleNamespace(status="published", manifest_json=value, checksum=checksum(value))
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "workspace_get", AsyncMock(return_value=version))
    db = SimpleNamespace(add=lambda _value: pytest.fail("Unsafe snapshot must not create a job"))
    with pytest.raises(HTTPException, match="production-run key") as error:
        await service.create_job(
            db,
            user_id="user",
            dataset_version_id="dataset",
            model_id=None,
            name="job",
            provider="external",
            config={},
            idempotency_key="request",
        )
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_queued_job_rechecks_snapshot_before_launching_provider(monkeypatch):
    value = manifest()
    value["items"][1]["sequence_key"] = value["items"][0]["sequence_key"]
    version = SimpleNamespace(status="published", manifest_json=value)
    claimed = SimpleNamespace(
        id="job",
        dataset_version_id="dataset",
        dataset_checksum=checksum(value),
        lease_owner="worker-a",
        attempt_count=1,
        provider="local",
        config_json={"seed": 42},
    )
    current = SimpleNamespace(
        status="failed", error_message="Dataset leakage detected across partitions."
    )
    finalize_failure = AsyncMock(return_value="failed")
    monkeypatch.setattr(service, "workspace_get", AsyncMock(side_effect=[version, current]))
    monkeypatch.setattr(service, "claim_job", AsyncMock(return_value=claimed))
    monkeypatch.setattr(service.training_repository, "finalize_failure", finalize_failure)
    monkeypatch.setattr(
        service, "get_training_provider", lambda _name: pytest.fail("Unsafe launch")
    )
    db = SimpleNamespace(commit=AsyncMock())
    result = await service.execute_job(db, job_id="job")
    assert result is current
    assert "leakage" in finalize_failure.call_args.kwargs["error_message"]
    assert finalize_failure.call_args.kwargs["lease_owner"] == "worker-a"
    assert finalize_failure.call_args.kwargs["attempt_count"] == 1
    db.commit.assert_awaited_once()
