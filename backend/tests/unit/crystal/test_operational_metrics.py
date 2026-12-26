from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.core.db import session as db_session
from backend.core.observability import prometheus_metrics
from backend.core.observability import service as observability_service
from backend.modules.crystal import operational_metrics
from backend.modules.crystal.cameras import service as camera_service
from backend.modules.crystal.cameras.schemas import RuntimeHealthMetrics
from backend.modules.crystal.inspections import service as inspection_service
from backend.modules.crystal.integrations import delivery as delivery_state
from prometheus_client import REGISTRY


def _sample(name: str, labels: dict[str, str] | None = None) -> float:
    return REGISTRY.get_sample_value(name, labels or {}) or 0.0


def test_execution_metrics_include_actual_provider_and_keep_latency_distinct():
    inference_before = _sample("crystal_inspection_inference_duration_seconds_count")
    end_to_end_before = _sample("crystal_inspection_end_to_end_duration_seconds_count")
    provider_before = _sample(
        "crystal_inspection_provider_inference_duration_seconds_count",
        {"provider": "onnx-cpu"},
    )

    inspection_service._observe_execution_metrics(
        decision="PASS",
        execution_status="completed",
        inference_ms=25.0,
        end_to_end_ms=80.0,
        provider="onnx-cpu",
    )

    assert _sample("crystal_inspection_inference_duration_seconds_count") == inference_before + 1
    assert _sample("crystal_inspection_end_to_end_duration_seconds_count") == end_to_end_before + 1
    assert (
        _sample(
            "crystal_inspection_provider_inference_duration_seconds_count",
            {"provider": "onnx-cpu"},
        )
        == provider_before + 1
    )


def test_execution_metrics_bound_unknown_provider_labels():
    unknown_before = _sample(
        "crystal_inspection_provider_inference_duration_seconds_count",
        {"provider": "unknown"},
    )

    inspection_service._observe_execution_metrics(
        decision="PASS",
        execution_status="completed",
        inference_ms=10.0,
        end_to_end_ms=20.0,
        provider="camera-17/raw/url?secret=value",
    )

    assert (
        _sample(
            "crystal_inspection_provider_inference_duration_seconds_count",
            {"provider": "unknown"},
        )
        == unknown_before + 1
    )
    assert (
        REGISTRY.get_sample_value(
            "crystal_inspection_provider_inference_duration_seconds_count",
            {"provider": "camera-17/raw/url?secret=value"},
        )
        is None
    )


@pytest.mark.asyncio
async def test_broker_ack_records_durable_latency_without_high_cardinality_labels():
    created = datetime(2026, 1, 1, tzinfo=UTC)
    acked = created + timedelta(seconds=7)
    delivery = SimpleNamespace(
        created_at=created,
        broker_message_id=None,
        broker_acked_at=None,
        delivered_at=None,
        status="pending",
        last_error="old",
        next_attempt_at=acked,
    )
    before = _sample(
        "crystal_result_durable_ack_duration_seconds_count",
        {"ack_type": "broker", "protocol": "mqtt"},
    )

    await delivery_state.record_broker_ack(
        delivery,
        broker_message_id="message-1",
        protocol="mqtt",
        now=acked,
    )

    labels = {"ack_type": "broker", "protocol": "mqtt"}
    assert _sample("crystal_result_durable_ack_duration_seconds_count", labels) == before + 1
    assert _sample("crystal_result_durable_ack_duration_seconds_sum", labels) >= 7.0


@pytest.mark.asyncio
async def test_downstream_ack_records_separate_durable_latency():
    created = datetime(2026, 1, 1, tzinfo=UTC)
    delivered = created + timedelta(seconds=4)
    acknowledged = created + timedelta(seconds=11)
    delivery = SimpleNamespace(
        id="delivery",
        created_at=created,
        broker_acked_at=delivered,
        delivered_at=delivered,
        acknowledged_at=None,
        status="delivered",
        payload_json={"sequence_id": "sequence-1"},
    )
    integration = SimpleNamespace(id="integration", protocol="mqtt")

    class Repo:
        async def find_delivery_by_key(self, **_kwargs):
            return delivery

        async def find_sequence_trigger(self, **_kwargs):
            return SimpleNamespace(product_id="product-1")

    before = _sample(
        "crystal_result_durable_ack_duration_seconds_count",
        {"ack_type": "downstream", "protocol": "mqtt"},
    )

    await delivery_state.acknowledge_downstream(
        object(),
        Repo(),
        integration,
        sequence_id="sequence-1",
        product_id="product-1",
        now=acknowledged,
    )

    labels = {"ack_type": "downstream", "protocol": "mqtt"}
    assert _sample("crystal_result_durable_ack_duration_seconds_count", labels) == before + 1
    assert _sample("crystal_result_durable_ack_duration_seconds_sum", labels) >= 11.0


@pytest.mark.asyncio
async def test_delivery_failures_use_bounded_protocol_labels():
    delivery = SimpleNamespace(
        attempt_count=0,
        last_error=None,
        status="pending",
        next_attempt_at=None,
    )
    before = _sample("crystal_industrial_delivery_failures_total", {"protocol": "mqtt"})

    await delivery_state.mark_delivery_failure(
        delivery,
        error_type="TimeoutError",
        protocol="mqtt",
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert _sample("crystal_industrial_delivery_failures_total", {"protocol": "mqtt"}) == before + 1
    assert (
        REGISTRY.get_sample_value(
            "crystal_industrial_delivery_failures_total", {"protocol": "TimeoutError"}
        )
        is None
    )


def test_reconnects_are_counted_only_after_an_observed_disconnection():
    integration = SimpleNamespace(
        status="error",
        capability_json={},
        last_report_at=None,
        last_error=None,
    )
    before = _sample("crystal_industrial_reconnects_total", {"protocol": "mqtt"})

    def report(connected: bool, moment: datetime):
        return delivery_state.apply_capability_report(
            integration,
            protocol="mqtt",
            connected=connected,
            heartbeat=connected,
            detail="fixture",
            failure_detail=None if connected else "disconnected",
            error_type=None,
            reported_by="runtime_connector",
            now=moment,
        )

    report(True, datetime(2026, 1, 1, tzinfo=UTC))
    report(False, datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=1))
    report(True, datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=2))

    assert _sample("crystal_industrial_reconnects_total", {"protocol": "mqtt"}) == before + 1


def test_outbox_snapshot_metrics_cover_backlog_bytes_and_age_with_bounded_labels():
    prometheus_metrics.observe_crystal_outbox_snapshot(
        "industrial", backlog=3, bytes=1234, oldest_age_seconds=4.5
    )

    assert _sample("crystal_outbox_backlog", {"outbox": "industrial"}) == 3
    assert _sample("crystal_outbox_bytes", {"outbox": "industrial"}) == 1234
    assert _sample("crystal_outbox_oldest_age_seconds", {"outbox": "industrial"}) == 4.5

    prometheus_metrics.observe_crystal_outbox_snapshot(
        "station-17/raw/url", backlog=1, bytes=20, oldest_age_seconds=2
    )
    assert _sample("crystal_outbox_backlog", {"outbox": "unknown"}) == 1
    assert (
        REGISTRY.get_sample_value("crystal_outbox_backlog", {"outbox": "station-17/raw/url"})
        is None
    )


@pytest.mark.asyncio
async def test_outbox_collector_reads_each_durable_store():
    rows = {
        "crystal_inspection_dispatch_outbox": {
            "backlog": 2,
            "bytes": 200,
            "oldest_age_seconds": 5.0,
        },
        "crystal_training_outbox": {
            "backlog": 1,
            "bytes": 100,
            "oldest_age_seconds": 3.0,
        },
        "crystal_industrial_deliveries": {
            "backlog": 4,
            "bytes": 400,
            "oldest_age_seconds": 7.0,
        },
    }

    class Result:
        def __init__(self, row):
            self.row = row

        def mappings(self):
            return self

        def one(self):
            return self.row

    class DB:
        async def execute(self, statement, _params):
            sql = str(statement)
            table = next(name for name in rows if name in sql)
            return Result(rows[table])

    await operational_metrics.collect_outbox_metrics(DB())

    for store, row in (
        ("inspection", rows["crystal_inspection_dispatch_outbox"]),
        ("training", rows["crystal_training_outbox"]),
        ("industrial", rows["crystal_industrial_deliveries"]),
    ):
        assert _sample("crystal_outbox_backlog", {"outbox": store}) == row["backlog"]
        assert _sample("crystal_outbox_bytes", {"outbox": store}) == row["bytes"]
        assert (
            _sample("crystal_outbox_oldest_age_seconds", {"outbox": store})
            == row["oldest_age_seconds"]
        )


@pytest.mark.asyncio
async def test_worker_health_refreshes_crystal_outbox_metrics(monkeypatch):
    collector = AsyncMock()
    monkeypatch.setattr(operational_metrics, "collect_outbox_metrics", collector)
    monkeypatch.setattr(
        observability_service, "worker_queue_snapshot", AsyncMock(return_value=(0, set()))
    )
    monkeypatch.setattr(observability_service, "queue_depths", AsyncMock(return_value={}))

    class Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setattr(db_session, "SessionLocal", Session)
    service = observability_service.ObservabilityService(settings)

    await service._worker_status("2026-01-01T00:00:00+00:00")

    collector.assert_awaited_once()


def test_runtime_heartbeat_fields_are_aggregated_without_camera_labels():
    payload = {
        "frames_acquired": 1,
        "frames_inferred": 1,
        "frames_dropped": 0,
        "missed_triggers": 0,
        "trigger_timeouts": 0,
        "fps": 1,
        "status": "running",
        "continuous_queue_backlog": 2,
        "continuous_queue_oldest_age_seconds": 5.0,
        "trigger_queue_backlog": 1,
        "trigger_queue_oldest_age_seconds": 2.0,
        "spool_backlog": 3,
        "spool_bytes": 30,
        "spool_oldest_age_seconds": 4.0,
        "reconnects": 2,
        "delivery_failures": 1,
        "provider": "onnx-cpu",
    }
    current = RuntimeHealthMetrics.model_validate(payload).model_dump(mode="json")
    before_backlog = _sample("crystal_runtime_queue_backlog", {"queue": "continuous"})
    before_bytes = _sample("crystal_runtime_spool_bytes")
    before_reconnects = _sample("crystal_runtime_reconnects_total")

    operational_metrics.observe_runtime_health("camera-a", current, {})
    second = dict(current, continuous_queue_backlog=3, spool_bytes=70, reconnects=4)
    operational_metrics.observe_runtime_health("camera-b", second, {})

    assert _sample("crystal_runtime_queue_backlog", {"queue": "continuous"}) == before_backlog + 5
    assert _sample("crystal_runtime_queue_oldest_age_seconds", {"queue": "continuous"}) == 5
    assert _sample("crystal_runtime_spool_bytes") == before_bytes + 100
    assert _sample("crystal_runtime_reconnects_total") == before_reconnects + 6
    assert _sample("crystal_runtime_actual_provider", {"provider": "onnx-cpu"}) == 1
    assert REGISTRY.get_sample_value("crystal_runtime_queue_backlog", {"queue": "camera-a"}) is None


def test_camera_health_exports_runtime_operational_signals():
    camera = SimpleNamespace(
        id="camera-wiring",
        health_json={
            "continuous_queue_backlog": 7,
            "continuous_queue_oldest_age_seconds": 3.0,
            "spool_backlog": 2,
            "spool_bytes": 70,
            "spool_oldest_age_seconds": 1.0,
            "reconnects": 3,
            "delivery_failures": 2,
            "provider": "mock",
        },
    )
    before = _sample("crystal_runtime_queue_backlog", {"queue": "continuous"})

    camera_service._observe_camera_health(camera, {}, heartbeat=True)

    assert _sample("crystal_runtime_queue_backlog", {"queue": "continuous"}) == before + 7
    assert _sample("crystal_runtime_spool_bytes") >= 70
    assert _sample("crystal_runtime_actual_provider", {"provider": "mock"}) == 1
