"""Worker evidence, rather than API-host files, controls local submission."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from backend.modules.crystal import service
from backend.modules.crystal.training import readiness
from backend.modules.crystal.training.schemas import TrainingJobCreate


def test_yolo26_checkpoint_is_an_approved_training_base():
    payload = TrainingJobCreate(dataset_version_id="dataset", name="job", base_model="yolo26n.pt")
    assert payload.base_model == "yolo26n.pt"


@pytest.mark.parametrize("age", [0, 120])
def test_local_readiness_requires_fresh_worker_evidence(monkeypatch, age):
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    client.scan_iter.return_value = ["worker"]
    client.get.return_value = json.dumps(
        {
            "seen_at": (datetime.now(UTC) - timedelta(seconds=age)).isoformat(),
            "queue": readiness.settings.CELERY_AI_BATCH_QUEUE,
            "base_models": ["yolo26n.pt"],
            "devices": ["cpu"],
        }
    )
    monkeypatch.setattr(readiness, "_redis", lambda: client)
    assert bool(readiness.ready_training_workers()) is (age == 0)


def test_redis_failure_disables_local_training(monkeypatch):
    monkeypatch.setattr(readiness, "_redis", Mock(side_effect=RuntimeError("unavailable")))
    assert readiness.ready_training_workers() == []


def test_healthy_worker_enables_local_training(monkeypatch):
    monkeypatch.setattr(
        service,
        "ready_training_workers",
        lambda: [{"base_models": ["yolo26n.pt", "crystal_conv_autoencoder"], "devices": ["cpu"]}],
    )
    local = service.training_provider_capabilities()["local"]
    assert local.enabled and local.ready
    assert "yolo26n.pt" in local.base_models
    assert local.devices == ("cpu",)
