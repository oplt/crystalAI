import errno
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from crystal_runtime.communication.api_client import APIError
from crystal_runtime.communication.event_publisher import EventPublisher
from crystal_runtime.config import RuntimeConfig
from crystal_runtime.contracts import (
    ImageFrame,
    RuntimeEngineCapability,
    RuntimeEvent,
    RuntimeHealth,
)
from crystal_runtime.pipeline.continuous import ContinuousPipeline
from crystal_runtime.pipeline.frame_buffer import BoundedFrameBuffer


def _frame(acquired_at: datetime) -> ImageFrame:
    return ImageFrame(
        source="fixture",
        image=np.zeros((2, 2, 3), dtype=np.uint8),
        width=2,
        height=2,
        channels=3,
        acquired_at=acquired_at,
    )


def _event(acquired_at: datetime) -> RuntimeEvent:
    return RuntimeEvent(
        event_id="event-1",
        frame_number=1,
        acquired_at=acquired_at,
        result={
            "model_id": "model-1",
            "model_version": "v1",
            "image_width": 2,
            "image_height": 2,
            "detections": [],
        },
        health=RuntimeHealth(status="running"),
    )


def test_runtime_health_accepts_optional_operational_fields():
    health = RuntimeHealth(
        status="running",
        continuous_queue_backlog=2,
        continuous_queue_oldest_age_seconds=1.5,
        trigger_queue_backlog=1,
        trigger_queue_oldest_age_seconds=0.5,
        spool_backlog=3,
        spool_bytes=123,
        spool_oldest_age_seconds=4.5,
        reconnects=2,
        delivery_failures=1,
        provider="onnx-cpu",
        engine_capabilities={
            "ocr": RuntimeEngineCapability(
                name="ocr",
                available=True,
                version="tesseract 5.3.0",
            )
        },
    )

    assert health.continuous_queue_backlog == 2
    assert health.continuous_queue_oldest_age_seconds == 1.5
    assert health.trigger_queue_backlog == 1
    assert health.spool_backlog == 3
    assert health.spool_bytes == 123
    assert health.reconnects == 2
    assert health.delivery_failures == 1
    assert health.provider == "onnx-cpu"
    assert health.engine_capabilities["ocr"].available is True


def test_bounded_frame_buffer_reports_oldest_acquisition_age():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    buffer = BoundedFrameBuffer(capacity=2)
    buffer.put(_frame(now - timedelta(seconds=5)))

    assert buffer.oldest_age_seconds(now=now) == 5


def test_event_publisher_reports_durable_spool_snapshot(tmp_path):
    now = datetime(2026, 1, 1, tzinfo=UTC)

    class FailingClient:
        def publish_event(self, _event):
            raise RuntimeError("broker unavailable")

    publisher = EventPublisher(FailingClient(), buffer_dir=tmp_path)
    try:
        publisher.publish(_event(now - timedelta(seconds=3)))
    except RuntimeError:
        pass

    snapshot = publisher.spool_snapshot(now=now)
    paths = list(tmp_path.glob("*.json"))
    assert snapshot["backlog"] == 1
    assert len(paths) == 1
    assert snapshot["bytes"] == paths[0].stat().st_size
    assert snapshot["oldest_age_seconds"] == 3
    assert publisher.delivery_failures == 1


def test_continuous_health_snapshot_aggregates_queue_spool_and_provider():
    now = datetime.now(UTC)

    class Source:
        reconnect_count = 2

    class Provider:
        name = "onnx-cpu"

    class Pipeline:
        _provider = Provider()

    class Publisher:
        delivery_failures = 1

        def spool_snapshot(self):
            return {"backlog": 2, "bytes": 50, "oldest_age_seconds": 1.25}

    pipeline = ContinuousPipeline(
        config=RuntimeConfig(),
        provider=Provider(),
        source=Source(),
        pipeline=Pipeline(),
        event_publisher=Publisher(),
    )
    pipeline.frame_buffer.put(_frame(now - timedelta(seconds=2)))
    pipeline.trigger_buffer.put(_frame(now - timedelta(seconds=1)))

    health = pipeline.snapshot_health()

    assert health.continuous_queue_backlog == 1
    assert health.continuous_queue_oldest_age_seconds >= 2
    assert health.trigger_queue_backlog == 1
    assert health.trigger_queue_oldest_age_seconds >= 1
    assert health.spool_backlog == 2
    assert health.spool_bytes == 50
    assert health.spool_oldest_age_seconds == 1.25
    assert health.reconnects == 2
    assert health.delivery_failures == 1
    assert health.provider == "onnx-cpu"


def test_continuous_health_degrades_malformed_spool_values():
    class Source:
        reconnect_count = 0

    class Provider:
        name = "onnx-cpu"

    class Pipeline:
        _provider = Provider()

    publisher = SimpleNamespace(
        spool_snapshot=lambda: {"backlog": None},
        delivery_failures=0,
    )
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(),
        provider=Provider(),
        source=Source(),
        pipeline=Pipeline(),
        event_publisher=publisher,
    )
    try:
        health = pipeline.snapshot_health()
        assert health.spool_backlog == 0
        assert health.status == "error"
    finally:
        pipeline.close()


def test_enospc_spool_failure_is_retryable_and_leaves_no_partial_event(tmp_path, monkeypatch):
    class FailingClient:
        def publish_event(self, _event):
            raise RuntimeError("control plane unavailable")

    publisher = EventPublisher(FailingClient(), buffer_dir=tmp_path)
    real_open = os.open

    def fail_temporary_write(path, *args, **kwargs):
        if str(path).endswith(".tmp"):
            raise OSError(errno.ENOSPC, "injected disk full")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(
        "crystal_runtime.communication.event_publisher.os.open", fail_temporary_write
    )

    with pytest.raises(APIError) as error:
        publisher.publish(_event(datetime.now(UTC)))

    assert error.value.retryable is True
    assert not list(tmp_path.glob("*.json"))
    assert not list(tmp_path.glob(".*.tmp"))
    assert publisher.delivery_failures == 1
