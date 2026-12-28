from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.integrations import adapters, service
from backend.modules.crystal.integrations.adapters import MqttAdapter, OpcUaAdapter
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialTrigger,
)
from backend.modules.crystal.integrations.schemas import (
    IndustrialIntegrationResponse,
    IndustrialRuntimeTriggerRequest,
)
from fastapi import HTTPException
from pydantic import ValidationError


def _integration(**overrides):
    values = dict(
        id="integration",
        protocol="mqtt",
        endpoint="mqtts://broker.local:8883",
        station_id="station",
        node_mappings_json={
            "trigger_topic": "factory/trigger",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
        },
        handshake_json={},
        timeout_settings_json={"timeout_ms": 1000},
        encrypted_credentials=None,
        certificate_pem=None,
        status="config_valid",
        capability_json={},
        last_report_at=None,
        last_heartbeat_at=None,
        last_error=None,
        created_by_id="user",
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_opcua_adapter_validates_required_node_handshake_mappings() -> None:
    result = OpcUaAdapter().test_connection(
        endpoint="opc.tcp://plc.local:4840",
        node_mappings={
            "trigger": "ns=2;s=Trigger",
            "ready": "ns=2;s=Ready",
            "busy": "ns=2;s=Busy",
            "result": "ns=2;s=Result",
            "ack": "ns=2;s=Ack",
        },
        handshake={"ready": True, "busy": True},
        credentials={},
        certificate_pem=None,
    )

    assert not result.connected
    assert not result.heartbeat
    assert result.configuration_valid


def test_mqtt_adapter_requires_result_and_heartbeat_topics() -> None:
    result = MqttAdapter().test_connection(
        endpoint="mqtts://broker.local:8883",
        node_mappings={
            "trigger_topic": "factory/trigger",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
            "ack_topic": "factory/ack",
        },
        handshake={},
        credentials={},
        certificate_pem=None,
    )

    assert not result.connected
    assert not result.heartbeat
    assert result.configuration_valid
    assert "factory-local runtime connector" in result.message


def test_mqtt_adapter_rejects_missing_mapping() -> None:
    result = MqttAdapter().test_connection(
        endpoint="mqtt://broker.local:1883",
        node_mappings={"trigger_topic": "factory/trigger"},
        handshake={},
        credentials={},
        certificate_pem=None,
    )

    assert not result.connected


def test_mqtt_adapter_rejects_wildcard_topics_and_high_qos() -> None:
    wildcard = MqttAdapter().test_connection(
        endpoint="mqtt://broker.local:1883",
        node_mappings={
            "trigger_topic": "factory/trigger/#",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
        },
        handshake={},
        credentials={},
        certificate_pem=None,
    )
    assert not wildcard.connected

    qos = MqttAdapter().test_connection(
        endpoint="mqtts://broker.local:8883",
        node_mappings={
            "trigger_topic": "factory/trigger",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
        },
        handshake={"qos": {"publish_qos": 2}},
        credentials={},
        certificate_pem=None,
    )
    assert not qos.connected
    qos_zero = MqttAdapter().test_connection(
        endpoint="mqtts://broker.local:8883",
        node_mappings={
            "trigger_topic": "factory/trigger",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
        },
        handshake={"qos": {"publish_qos": 0}},
        credentials={},
        certificate_pem=None,
    )
    assert not qos_zero.connected


def test_runtime_trigger_capture_metadata_requires_a_valid_window() -> None:
    started = datetime.now(UTC)
    issued_at = (started - timedelta(milliseconds=1)).isoformat()
    expires_at = (started + timedelta(seconds=1)).isoformat()
    request = IndustrialRuntimeTriggerRequest.model_validate(
        {
            "sequence_id": "sequence-1",
            "camera_id": "camera-1",
            "captured_at": started.isoformat(),
            "acquisition_started_at": started.isoformat(),
            "acquisition_ended_at": (started + timedelta(milliseconds=10)).isoformat(),
            "frame_number": 4,
            "issued_at": issued_at,
            "expires_at": expires_at,
        }
    )
    assert request.camera_id == "camera-1"
    assert request.frame_number == 4

    with pytest.raises(ValidationError, match="complete set"):
        IndustrialRuntimeTriggerRequest.model_validate(
            {"sequence_id": "sequence-1", "camera_id": "camera-1"}
        )
    with pytest.raises(ValidationError, match="within the acquisition window"):
        IndustrialRuntimeTriggerRequest.model_validate(
            {
                "sequence_id": "sequence-1",
                "camera_id": "camera-1",
                "captured_at": (started + timedelta(seconds=1)).isoformat(),
                "acquisition_started_at": started.isoformat(),
                "acquisition_ended_at": (started + timedelta(milliseconds=10)).isoformat(),
                "frame_number": 4,
                "issued_at": issued_at,
                "expires_at": expires_at,
            }
        )


@pytest.mark.asyncio
async def test_runtime_trigger_binds_capture_to_authenticated_camera(monkeypatch) -> None:
    integration = _integration()
    monkeypatch.setattr(service, "_repo", lambda _db: object())
    monkeypatch.setattr(service, "_station_integration", AsyncMock(return_value=integration))
    forwarded: dict = {}
    expected_trigger = SimpleNamespace(id="trigger")

    async def create_trigger(_db, **kwargs):
        forwarded.update(kwargs)
        return expected_trigger, None

    monkeypatch.setattr(service, "trigger_inspection", create_trigger)
    captured_at = datetime.now(UTC)
    payload = IndustrialRuntimeTriggerRequest(
        sequence_id="sequence-1",
        camera_id="camera-1",
        captured_at=captured_at,
        acquisition_started_at=captured_at - timedelta(milliseconds=5),
        acquisition_ended_at=captured_at + timedelta(milliseconds=5),
        frame_number=12,
        source_generation=3,
        issued_at=captured_at - timedelta(milliseconds=10),
        expires_at=captured_at + timedelta(milliseconds=10),
    )
    result = await service.runtime_trigger(
        SimpleNamespace(),
        user_id="user",
        station_id="station",
        payload=payload,
        camera_id="camera-1",
    )
    assert result is expected_trigger
    assert forwarded["camera_id"] == "camera-1"
    assert forwarded["frame_number"] == 12
    assert forwarded["source_generation"] == 3
    assert forwarded["captured_at"] == captured_at

    with pytest.raises(HTTPException) as error:
        await service.runtime_trigger(
            SimpleNamespace(),
            user_id="user",
            station_id="station",
            payload=payload,
            camera_id="different-camera",
        )
    assert error.value.status_code == 409


def test_mqtt_endpoint_allowlist_is_enforced(monkeypatch) -> None:
    monkeypatch.setattr(
        adapters,
        "settings",
        SimpleNamespace(
            INDUSTRIAL_MQTT_ALLOWED_HOSTS="allowed-broker.local",
            WEBHOOK_ALLOWED_HOSTS="",
            is_production=True,
        ),
    )
    rejected = MqttAdapter().test_connection(
        endpoint="mqtt://broker.local:1883",
        node_mappings=dict.fromkeys(
            ("trigger_topic", "result_topic", "heartbeat_topic"), "factory/x"
        ),
        handshake={},
        credentials={},
        certificate_pem=None,
    )
    assert not rejected.connected
    assert "allowlist" in rejected.message

    allowed = MqttAdapter().test_connection(
        endpoint="mqtts://allowed-broker.local:8883",
        node_mappings=dict.fromkeys(
            ("trigger_topic", "result_topic", "heartbeat_topic"), "factory/x"
        ),
        handshake={},
        credentials={},
        certificate_pem=None,
    )
    assert allowed.configuration_valid


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "protocol,endpoint,mappings",
    [
        (
            "opcua",
            "opc.tcp://192.0.2.1:4840",
            dict.fromkeys(["trigger", "ready", "busy", "result", "ack"], "node"),
        ),
        (
            "mqtt",
            "mqtts://192.0.2.1:8883",
            dict.fromkeys(["trigger_topic", "result_topic", "heartbeat_topic"], "topic"),
        ),
    ],
)
async def test_unreachable_server_never_connects(protocol, endpoint, mappings, monkeypatch):
    entity = _integration(
        protocol=protocol,
        endpoint=endpoint,
        node_mappings_json=mappings,
        last_heartbeat_at=datetime.now(UTC),
    )

    # The service must explicitly validate configuration, never probe these stubs.
    def unexpected_connection_test(*_args, **_kwargs):
        pytest.fail("Live connection testing is unavailable")

    monkeypatch.setattr(OpcUaAdapter, "test_connection", unexpected_connection_test)
    monkeypatch.setattr(MqttAdapter, "test_connection", unexpected_connection_test)
    monkeypatch.setattr(service, "get_integration", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock()))
    db = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock())
    await service.test_integration(db, user_id="user", integration_id=entity.id)
    assert entity.status == "config_valid"

    assert entity.last_heartbeat_at is None
    assert entity.capability_json["live_connection_supported"] is (protocol == "mqtt")
    assert entity.capability_json["connected"] is False
    with pytest.raises(HTTPException) as error:
        await service.heartbeat(db, user_id="user", integration_id=entity.id)
    assert error.value.status_code in {409, 501}
    assert entity.status == "config_valid"
    assert entity.last_heartbeat_at is None


@pytest.mark.asyncio
async def test_result_is_pending_until_transport_actually_delivers(monkeypatch):
    trigger = CrystalIndustrialTrigger(id="trigger", integration_id="integration", sequence_id="1")
    delivery = CrystalIndustrialDelivery(
        id="delivery", trigger_id="trigger", delivery_key="1", payload_json={"status": "queued"}
    )
    repo = SimpleNamespace(
        find_inspection_trigger=AsyncMock(return_value=trigger),
        get_delivery_for_trigger=AsyncMock(return_value=delivery),
        add_delivery=AsyncMock(),
    )
    monkeypatch.setattr(service, "IndustrialRepository", lambda _db: repo)
    db = SimpleNamespace(flush=AsyncMock())
    await service.record_inspection_result(
        db, inspection_id="inspection", status="completed", decision="PASS"
    )
    assert delivery.status == "pending"
    assert delivery.delivered_at is None
    assert delivery.broker_acked_at is None
    assert delivery.payload_json["result"] == "PASS"


@pytest.mark.asyncio
async def test_cannot_acknowledge_unsent_delivery(monkeypatch):
    delivery = CrystalIndustrialDelivery(id="delivery", trigger_id="trigger", status="pending")
    trigger = CrystalIndustrialTrigger(id="trigger", integration_id="integration", sequence_id="1")
    repo = SimpleNamespace(
        get_delivery=AsyncMock(return_value=delivery),
        get_trigger=AsyncMock(return_value=trigger),
        get_integration=AsyncMock(return_value=_integration()),
    )
    monkeypatch.setattr(service, "IndustrialRepository", lambda _db: repo)
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())
    with pytest.raises(HTTPException) as error:
        await service.acknowledge_delivery(db, user_id="user", delivery_id="delivery")
    assert error.value.status_code == 409
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_mqtt_heartbeat_requires_recent_observed_connection(monkeypatch):
    entity = _integration(status="connected")
    connected_report = dict(
        protocol="mqtt",
        connected=True,
        heartbeat=True,
        reported_by="runtime_connector",
        reported_at=datetime.now(UTC).isoformat(),
    )
    entity.capability_json = connected_report
    entity.last_report_at = datetime.now(UTC)
    monkeypatch.setattr(service, "get_integration", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())
    refreshed = await service.heartbeat(db, user_id="user", integration_id="integration")
    assert refreshed.status == "connected"
    assert refreshed.last_heartbeat_at is None
    db.commit.assert_not_awaited()

    entity.last_report_at = datetime.now(UTC) - timedelta(hours=1)
    entity.status = "config_valid"
    with pytest.raises(HTTPException) as error:
        await service.heartbeat(db, user_id="user", integration_id="integration")
    assert error.value.status_code == 409
    assert entity.status == "config_valid"

    entity.last_report_at = datetime.now(UTC)
    entity.capability_json["reported_by"] = "configuration_test"
    with pytest.raises(HTTPException) as unobserved:
        await service.heartbeat(db, user_id="user", integration_id="integration")
    assert unobserved.value.status_code == 409


@pytest.mark.asyncio
async def test_mqtt_test_clears_connected_state_when_configuration_is_invalid(monkeypatch):
    entity = _integration(
        node_mappings_json={},
        status="connected",
        capability_json={
            "protocol": "mqtt",
            "reported_by": "runtime_connector",
            "connected": True,
            "heartbeat": True,
        },
        last_report_at=datetime.now(UTC),
        last_heartbeat_at=datetime.now(UTC),
    )
    monkeypatch.setattr(service, "get_integration", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock()))
    db = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock())

    await service.test_integration(db, user_id="user", integration_id=entity.id)

    assert entity.status == "error"
    assert entity.capability_json["connected"] is False
    assert entity.capability_json["heartbeat"] is False
    assert entity.last_heartbeat_at is None
    assert entity.last_error


@pytest.mark.asyncio
async def test_mqtt_update_connection_config_clears_prior_connected_report(monkeypatch):
    entity = _integration(
        status="connected",
        capability_json={
            "protocol": "mqtt",
            "reported_by": "runtime_connector",
            "connected": True,
            "heartbeat": True,
        },
        last_report_at=datetime.now(UTC),
        last_heartbeat_at=datetime.now(UTC),
    )
    monkeypatch.setattr(service, "get_integration", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "require_station", AsyncMock())
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock()))
    db = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock())

    await service.update_integration(
        db,
        user_id="user",
        integration_id=entity.id,
        changes={"endpoint": "mqtts://new-broker.local:8883"},
    )

    assert entity.status == "config_valid"
    assert entity.capability_json["connected"] is False
    assert entity.capability_json["heartbeat"] is False
    assert entity.capability_json["reported_by"] == "configuration_test"
    assert entity.last_heartbeat_at is None
    assert entity.last_report_at is None


@pytest.mark.asyncio
async def test_webhook_heartbeat_requires_probe_result(monkeypatch):
    entity = _integration(protocol="webhook", endpoint="https://example.test/hook")
    monkeypatch.setattr(service, "get_integration", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock()))
    probe = AsyncMock(return_value=adapters.ConnectionTestResult(False, "Probe failed."))
    monkeypatch.setattr(adapters.WebhookAdapter, "test_connection", probe)
    db = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock())

    await service.heartbeat(db, user_id="user", integration_id=entity.id)
    assert probe.await_count == 1
    assert entity.status == "error"
    assert entity.last_heartbeat_at is None

    probe.return_value = adapters.ConnectionTestResult(
        True, "Probe succeeded.", heartbeat=True, configuration_valid=True
    )
    await service.heartbeat(db, user_id="user", integration_id=entity.id)
    assert entity.status == "connected"
    assert entity.last_heartbeat_at is not None


def test_stale_mqtt_report_and_unprobed_webhook_do_not_serialize_as_connected():
    now = datetime.now(UTC)
    base = dict(
        id="integration",
        station_id="station",
        name="Integration",
        endpoint="mqtts://broker.local:8883",
        node_mappings_json={},
        handshake_json={},
        timeout_settings_json={},
        status="connected",
        last_heartbeat_at=now,
        last_tested_at=None,
        last_report_at=now - timedelta(hours=1),
        last_error=None,
        created_by_id="user",
        created_at=now,
        updated_at=now,
    )
    mqtt = IndustrialIntegrationResponse.model_validate(
        {
            **base,
            "protocol": "mqtt",
            "capability_json": {
                "protocol": "mqtt",
                "reported_by": "runtime_connector",
                "connected": True,
            },
        }
    )
    assert mqtt.status == "degraded"
    mqtt.last_report_at = now
    mqtt.status = "connected"
    assert IndustrialIntegrationResponse.model_validate(mqtt).status == "connected"
    mqtt.capability_json = {**mqtt.capability_json, "reported_by": "configuration_test"}
    mqtt.status = "connected"
    assert IndustrialIntegrationResponse.model_validate(mqtt).status == "degraded"
    webhook = IndustrialIntegrationResponse.model_validate(
        {**base, "protocol": "webhook", "capability_json": {}}
    )
    assert webhook.status == "config_valid"


@pytest.mark.asyncio
async def test_connection_report_updates_observed_capability(monkeypatch):
    entity = _integration(status="error", last_error="previous failure")
    repo = SimpleNamespace(
        find_station_integration=AsyncMock(return_value=entity),
    )
    monkeypatch.setattr(service, "IndustrialRepository", lambda _db: repo)
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock()))
    db = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock())
    payload = SimpleNamespace(
        connected=False, heartbeat=False, detail="broker rejected credentials", error_type="Auth"
    )
    reported = await service.runtime_report_connection(
        db, user_id="user", station_id="station", payload=payload
    )
    assert reported.status == "error"
    assert reported.capability_json["connected"] is False
    assert reported.capability_json["failure_detail"] == "broker rejected credentials"
    assert reported.last_error == "broker rejected credentials"

    payload.connected = True
    payload.heartbeat = True
    payload.detail = "connected"
    reported = await service.runtime_report_connection(
        db, user_id="user", station_id="station", payload=payload
    )
    assert reported.status == "connected"
    assert reported.capability_json["heartbeat"] is True
    assert reported.last_error is None
