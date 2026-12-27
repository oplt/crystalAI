from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.observability import prometheus_metrics
from backend.modules.crystal import operational_metrics
from backend.modules.crystal.cameras import router as camera_router
from backend.modules.crystal.cameras import service as camera_service
from backend.modules.crystal.cameras.service import CameraService
from backend.modules.crystal.inspections import service as inspection_service
from backend.modules.crystal.inspections.schemas import RuntimeInferenceResponse
from backend.modules.crystal.integrations import service as industrial_service
from backend.modules.crystal.integrations.schemas import IndustrialRuntimeTriggerRequest
from fastapi import HTTPException


class _HistogramDouble:
    def __init__(self):
        self.observed = []

    def observe(self, value):
        self.observed.append(value)

    def labels(self, **_labels):
        return self


class _CounterDouble:
    def __init__(self):
        self.incremented = 0
        self.label_calls = []

    def labels(self, **labels):
        self.label_calls.append(labels)
        return self

    def inc(self, delta=1):
        self.incremented += delta


@pytest.mark.asyncio
async def test_runtime_connection_route_preserves_authenticated_camera_identity(monkeypatch):
    observed = {}

    async def report(db, *, user_id, station_id, payload, **extra):
        observed.update(
            db=db,
            user_id=user_id,
            station_id=station_id,
            payload=payload,
            extra=extra,
        )
        return "integration"

    monkeypatch.setattr(camera_router.industrial_service, "runtime_report_connection", report)
    monkeypatch.setattr(
        camera_router,
        "IndustrialIntegrationResponse",
        SimpleNamespace(model_validate=lambda value: value),
    )
    payload = SimpleNamespace(connected=True)
    database = object()
    camera = SimpleNamespace(id="camera", created_by_id="user", station_id="station")

    result = await camera_router.runtime_industrial_connection(payload, camera=camera, db=database)

    assert result == "integration"
    assert observed == {
        "db": database,
        "user_id": "user",
        "station_id": "station",
        "payload": payload,
        "extra": {"camera_id": "camera"},
    }


@pytest.mark.asyncio
async def test_trigger_route_preserves_authenticated_camera_identity(monkeypatch):
    observed = {}
    trigger = SimpleNamespace(
        id="trigger",
        integration_id="integration",
        inspection_id=None,
        sequence_id="sequence",
        product_id=None,
        batch_id=None,
        status="received",
        error_message=None,
        expires_at=None,
        created_at=None,
    )

    async def create_trigger(db, *, user_id, station_id, payload, **extra):
        observed.update(
            db=db,
            user_id=user_id,
            station_id=station_id,
            payload=payload,
            extra=extra,
        )
        return trigger

    monkeypatch.setattr(camera_router.industrial_service, "runtime_trigger", create_trigger)
    monkeypatch.setattr(camera_router, "IndustrialTriggerResponse", lambda **values: values)
    payload = SimpleNamespace()
    database = object()
    camera = SimpleNamespace(id="camera-a", created_by_id="user", station_id="station")

    await camera_router.runtime_industrial_trigger(payload, camera=camera, db=database)

    assert observed["extra"] == {"camera_id": "camera-a"}


@pytest.mark.asyncio
async def test_connection_report_accepts_and_audits_authenticated_camera(monkeypatch):
    entity = SimpleNamespace(
        id="integration",
        protocol="mqtt",
        station_id="station",
        status="error",
        capability_json={},
        last_report_at=None,
        last_heartbeat_at=None,
        last_error=None,
    )
    repo = SimpleNamespace(find_station_integration=AsyncMock(return_value=entity))
    audit = SimpleNamespace(log=AsyncMock())
    monkeypatch.setattr(industrial_service, "IndustrialRepository", lambda _db: repo)
    monkeypatch.setattr(industrial_service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(industrial_service, "AuditRepository", lambda _db: audit)
    database = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock())
    payload = SimpleNamespace(connected=True, heartbeat=True, detail=None, error_type=None)

    reported = await industrial_service.runtime_report_connection(
        database,
        user_id="user",
        station_id="station",
        payload=payload,
        camera_id="camera",
    )

    assert reported is entity
    assert audit.log.await_args.kwargs["metadata"]["camera_id"] == "camera"


@pytest.mark.asyncio
async def test_generic_trigger_can_bind_camera_without_capture_window(monkeypatch):
    now = datetime.now(UTC)
    integration = SimpleNamespace(timeout_settings_json={})
    expected_trigger = SimpleNamespace(id="trigger")
    repo = SimpleNamespace(find_sequence_trigger=AsyncMock(return_value=None))
    monkeypatch.setattr(industrial_service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(industrial_service, "get_integration", AsyncMock(return_value=integration))
    monkeypatch.setattr(industrial_service, "_repo", lambda _db: repo)
    monkeypatch.setattr(
        industrial_service, "_trigger_context", AsyncMock(return_value=(None, None))
    )
    monkeypatch.setattr(
        industrial_service,
        "_persist_unconfigured_trigger",
        AsyncMock(return_value=(expected_trigger, None)),
    )

    trigger, _inspection = await industrial_service.trigger_inspection(
        SimpleNamespace(),
        user_id="user",
        integration_id="integration",
        sequence_id="generic",
        product_id=None,
        batch_id=None,
        filename="generic.png",
        content=b"",
        content_type="image/png",
        issued_at=now,
        expires_at=now + timedelta(seconds=30),
        camera_id="camera-a",
    )

    assert trigger is expected_trigger


@pytest.mark.asyncio
async def test_runtime_trigger_rejects_payload_camera_override(monkeypatch):
    integration = SimpleNamespace(id="integration")
    monkeypatch.setattr(industrial_service, "_repo", lambda _db: object())
    monkeypatch.setattr(
        industrial_service, "_station_integration", AsyncMock(return_value=integration)
    )
    forwarded = {}

    async def create_trigger(_db, **kwargs):
        forwarded.update(kwargs)
        return SimpleNamespace(id="trigger"), None

    monkeypatch.setattr(industrial_service, "trigger_inspection", create_trigger)
    captured_at = datetime.now(UTC)
    payload = IndustrialRuntimeTriggerRequest(
        sequence_id="sequence-capture",
        camera_id="camera-a",
        captured_at=captured_at,
        acquisition_started_at=captured_at - timedelta(seconds=1),
        acquisition_ended_at=captured_at + timedelta(seconds=1),
        frame_number=7,
        issued_at=captured_at - timedelta(seconds=2),
        expires_at=captured_at + timedelta(seconds=2),
    )

    await industrial_service.runtime_trigger(
        SimpleNamespace(),
        user_id="user",
        station_id="station",
        payload=payload,
        camera_id="camera-a",
    )

    assert forwarded["camera_id"] == "camera-a"
    with pytest.raises(HTTPException) as error:
        await industrial_service.runtime_trigger(
            SimpleNamespace(),
            user_id="user",
            station_id="station",
            payload=payload.model_copy(update={"camera_id": "camera-b"}),
            camera_id="camera-a",
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_persist_runtime_result_observes_creation_to_completion_latency(monkeypatch):
    inspection = SimpleNamespace(
        id="inspection",
        execution_status="RUNNING",
        created_at=datetime.now(UTC) - timedelta(seconds=2),
    )
    response = RuntimeInferenceResponse(
        inspection_id="inspection",
        model_version_id="version",
        model_version="v1",
        inference_latency_ms=5,
        runtime_latency_ms=20,
        rule_evaluation={"decision": "PASS", "results": []},
    )
    repository = SimpleNamespace(save_result=AsyncMock(return_value=SimpleNamespace()))
    monkeypatch.setattr(
        inspection_service.repository, "InspectionRepository", lambda _db: repository
    )
    monkeypatch.setattr(
        inspection_service.repository,
        "update_inspection_result",
        AsyncMock(return_value=inspection),
    )
    monkeypatch.setattr(inspection_service, "_record_industrial_result", AsyncMock())
    observed = {}
    monkeypatch.setattr(
        inspection_service,
        "_observe_execution_metrics",
        lambda **kwargs: observed.update(kwargs),
    )

    await inspection_service.persist_runtime_result(AsyncMock(), inspection, response)

    assert observed["inference_ms"] == 5
    assert observed["end_to_end_ms"] >= 1500


def test_camera_execution_metrics_skip_implausible_latency_samples(monkeypatch):
    inference = _HistogramDouble()
    provider_inference = _HistogramDouble()
    end_to_end = _HistogramDouble()
    outcomes = _CounterDouble()
    monkeypatch.setattr(
        prometheus_metrics, "crystal_inspection_inference_duration_seconds", inference
    )
    monkeypatch.setattr(
        prometheus_metrics,
        "crystal_inspection_provider_inference_duration_seconds",
        provider_inference,
    )
    monkeypatch.setattr(
        prometheus_metrics, "crystal_inspection_end_to_end_duration_seconds", end_to_end
    )
    monkeypatch.setattr(prometheus_metrics, "crystal_inspection_outcomes_total", outcomes)
    monkeypatch.setattr(
        camera_service,
        "_result_values",
        lambda _event: {
            "decision": "PASS",
            "inference_latency_ms": float("inf"),
            "end_to_end_latency_ms": 1_000_000_000_000.0,
            "lineage_json": {},
        },
    )
    event = SimpleNamespace(acquired_at=datetime.now(UTC))
    inspection = SimpleNamespace(
        created_at=datetime.now(UTC), started_at=None, execution_status="COMPLETED"
    )

    camera_service._observe_camera_execution_metrics(inspection, event)

    assert inference.observed == []
    assert provider_inference.observed == []
    assert all(0.0 <= value <= 300.0 for value in end_to_end.observed)
    assert outcomes.incremented == 1


def test_camera_execution_metrics_skip_stale_acquisition_timestamps(monkeypatch):
    inference = _HistogramDouble()
    provider_inference = _HistogramDouble()
    end_to_end = _HistogramDouble()
    outcomes = _CounterDouble()
    monkeypatch.setattr(
        prometheus_metrics, "crystal_inspection_inference_duration_seconds", inference
    )
    monkeypatch.setattr(
        prometheus_metrics,
        "crystal_inspection_provider_inference_duration_seconds",
        provider_inference,
    )
    monkeypatch.setattr(
        prometheus_metrics, "crystal_inspection_end_to_end_duration_seconds", end_to_end
    )
    monkeypatch.setattr(prometheus_metrics, "crystal_inspection_outcomes_total", outcomes)
    monkeypatch.setattr(
        camera_service,
        "_result_values",
        lambda _event: {
            "decision": "PASS",
            "inference_latency_ms": 5.0,
            "end_to_end_latency_ms": None,
            "lineage_json": {},
        },
    )
    event = SimpleNamespace(acquired_at=datetime(2000, 1, 1, tzinfo=UTC))
    inspection = SimpleNamespace(
        created_at=datetime.now(UTC), started_at=None, execution_status="COMPLETED"
    )

    camera_service._observe_camera_execution_metrics(inspection, event)

    assert end_to_end.observed == []
    assert outcomes.incremented == 1


def test_event_updates_camera_health_snapshot_for_delta_metrics():
    camera = SimpleNamespace(
        preview_updated_at=None, updated_at=None, health_json={"missed_triggers": 1}
    )
    event = SimpleNamespace(
        acquired_at=datetime.now(UTC),
        health=SimpleNamespace(model_dump=lambda **_kwargs: {"missed_triggers": 4}),
    )

    CameraService._update_camera_for_event(
        camera,
        event,
        preview_key=None,
        preview_content=None,
        now=datetime.now(UTC),
    )

    assert camera.health_json == {"missed_triggers": 4}


def test_outbox_backlog_queries_include_retryable_and_ack_pending_rows():
    statuses = {
        store: status_set for store, _table, status_set in operational_metrics._OUTBOX_QUERIES
    }

    # Failed rows remain actionable through the existing replay/requeue paths;
    # delivered industrial rows still await downstream acknowledgement.
    assert statuses == {
        "inspection": "('pending', 'failed')",
        "training": "('pending', 'leased')",
        "industrial": "('pending', 'delivered', 'failed')",
    }


def test_camera_capture_miss_counters_use_deltas_without_camera_labels(monkeypatch):
    counter = _CounterDouble()
    monkeypatch.setattr(prometheus_metrics, "crystal_camera_missed_triggers_total", counter)
    camera = SimpleNamespace(id="camera-secret", health_json={"missed_triggers": 4})

    try:
        camera_service._observe_camera_health(camera, {"missed_triggers": 1})

        assert counter.incremented == 3
        assert counter.label_calls == []
    finally:
        operational_metrics.forget_runtime_health("camera-secret")


@pytest.mark.asyncio
async def test_delete_camera_forgets_aggregate_runtime_state(monkeypatch):
    camera = SimpleNamespace(id="camera", preview_storage_key=None)
    service = CameraService(AsyncMock())
    monkeypatch.setattr(service, "get_camera", AsyncMock(return_value=camera))
    monkeypatch.setattr(service, "_discard_unreferenced_preview", AsyncMock())
    monkeypatch.setattr(camera_service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(
        camera_service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock())
    )
    forgotten = []
    monkeypatch.setattr(operational_metrics, "forget_runtime_health", forgotten.append)

    await service.delete_camera(user_id="user", camera_id="camera")

    assert forgotten == ["camera"]
