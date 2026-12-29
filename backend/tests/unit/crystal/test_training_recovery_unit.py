"""Focused regressions for training attempt and dispatch fencing."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.crystal.training import providers, service
from backend.modules.crystal.training.repository import TrainingAttempt


@pytest.mark.asyncio
async def test_heartbeat_failure_stops_provider_and_preserves_attempt(monkeypatch):
    observed = {}

    class Provider:
        def execute(self, **kwargs):
            observed["cancel"] = kwargs["cancel_check"]()
            observed["attempt_count"] = kwargs["attempt_count"]
            return SimpleNamespace()

    config = {
        "epochs": 50,
        "batch_size": 16,
        "image_size": 640,
        "learning_rate": 0.001,
        "seed": 42,
        "base_model": "yolo11n.pt",
        "device": "cpu",
    }
    claimed = SimpleNamespace(
        id="job",
        provider="local",
        config_json=config,
        seed=42,
        timeout_seconds=60,
        max_items=10,
    )
    attempt = TrainingAttempt(job_id="job", lease_owner="worker-a", attempt_count=3)
    heartbeat = AsyncMock(return_value=False)
    complete = AsyncMock()
    monkeypatch.setattr(service, "get_training_provider", lambda _name: Provider())
    monkeypatch.setattr(service, "_attempt_active", AsyncMock(return_value=True))
    monkeypatch.setattr(service.training_repository, "heartbeat_job", heartbeat)
    monkeypatch.setattr(service, "_complete_local_training", complete)

    await service._execute_claimed_training(Mock(), claimed, SimpleNamespace(), attempt)

    assert observed == {"cancel": True, "attempt_count": 3}
    assert heartbeat.call_args.kwargs["lease_owner"] == "worker-a"
    assert heartbeat.call_args.kwargs["attempt_count"] == 3
    complete.assert_awaited_once()


@pytest.mark.asyncio
async def test_dispatch_forwards_attempt_and_fences_ack(monkeypatch):
    event = SimpleNamespace(
        job_id="job",
        event_id="event",
        lease_owner="dispatcher-a",
        payload_json={"job_id": "job", "attempt": 3},
    )
    claim = AsyncMock(return_value=[event])
    published = AsyncMock(return_value=True)
    failed = AsyncMock(return_value=True)
    monkeypatch.setattr(service.training_repository, "claim_outbox_rows", claim)
    monkeypatch.setattr(service.training_repository, "mark_outbox_published", published)
    monkeypatch.setattr(service.training_repository, "mark_outbox_failure", failed)
    calls = {}

    def publisher(**kwargs):
        calls.update(kwargs)

    db = Mock()
    assert await service.dispatch_training_outbox(db, publisher=publisher) == 1
    assert calls == {"job_id": "job", "event_id": "event", "attempt": 3}
    assert claim.call_args.kwargs["lease_owner"]
    published.assert_awaited_once_with(db, event_id="event", lease_owner="dispatcher-a")
    failed.assert_not_awaited()


def test_export_keys_are_attempt_scoped(tmp_path):
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    first_artifact = output_dir / "first.onnx"
    second_artifact = output_dir / "second.onnx"
    first_artifact.write_bytes(b"first")
    second_artifact.write_bytes(b"second")
    dataset = SimpleNamespace(checksum="a" * 64)
    uploads = {}

    def upload_bytes_sync(*, object_key, body, content_type):
        assert content_type == "application/octet-stream"
        uploads[object_key] = body

    storage = SimpleNamespace(upload_bytes_sync=upload_bytes_sync)

    def payload(path):
        return {
            "onnx_path": str(path),
            "metrics": {},
            "seed": 42,
            "dependencies": {},
        }

    first = providers._publish_export(
        storage,
        "job",
        dataset,
        payload(first_artifact),
        "",
        "",
        output_dir=output_dir,
        max_output_bytes=1024,
        attempt_count=2,
    )
    second = providers._publish_export(
        storage,
        "job",
        dataset,
        payload(second_artifact),
        "",
        "",
        output_dir=output_dir,
        max_output_bytes=1024,
        attempt_count=3,
    )

    assert first.export_storage_key.endswith("/attempt-2/model.onnx")
    assert second.export_storage_key.endswith("/attempt-3/model.onnx")
    assert first.export_storage_key != second.export_storage_key
    assert uploads[first.export_storage_key] == b"first"
    assert uploads[second.export_storage_key] == b"second"
