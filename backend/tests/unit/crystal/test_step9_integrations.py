from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.integrations import service
from backend.modules.crystal.integrations.adapters import (
    MqttAdapter,
    OpcUaAdapter,
)
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialTrigger,
)
from fastapi import HTTPException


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
        },
        handshake={},
        credentials={},
        certificate_pem=None,
    )

    assert not result.connected
    assert not result.heartbeat
    assert result.configuration_valid


def test_mqtt_adapter_rejects_missing_mapping() -> None:
    result = MqttAdapter().test_connection(
        endpoint="mqtt://broker.local:1883",
        node_mappings={"trigger_topic": "factory/trigger"},
        handshake={},
        credentials={},
        certificate_pem=None,
    )

    assert not result.connected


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
            "mqtt://192.0.2.1:1883",
            dict.fromkeys(["trigger_topic", "result_topic", "heartbeat_topic"], "topic"),
        ),
    ],
)
async def test_unreachable_server_never_connects(protocol, endpoint, mappings, monkeypatch):
    entity = SimpleNamespace(
        protocol=protocol,
        endpoint=endpoint,
        node_mappings_json=mappings,
        handshake_json={},
        encrypted_credentials=None,
        certificate_pem=None,
        status="connected",
        last_heartbeat_at=datetime.now(UTC),
        id="integration",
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
    assert entity.last_error is None
    with pytest.raises(HTTPException) as error:
        await service.heartbeat(db, user_id="user", integration_id=entity.id)
    assert error.value.status_code == 501
    assert entity.status == "config_valid"
    assert entity.last_heartbeat_at is None


@pytest.mark.asyncio
async def test_result_is_pending_until_transport_actually_delivers():
    trigger = CrystalIndustrialTrigger(id="trigger", integration_id="integration", sequence_id="1")
    delivery = CrystalIndustrialDelivery(
        id="delivery", trigger_id="trigger", delivery_key="1", payload_json={"status": "queued"}
    )
    results = [
        SimpleNamespace(scalar_one_or_none=lambda item=item: item) for item in (trigger, delivery)
    ]
    db = SimpleNamespace(execute=AsyncMock(side_effect=results), flush=AsyncMock())
    await service.record_inspection_result(
        db, inspection_id="inspection", status="completed", decision="PASS"
    )
    assert delivery.status == "pending"
    assert delivery.delivered_at is None
    assert delivery.payload_json["result"] == "PASS"


@pytest.mark.asyncio
async def test_cannot_acknowledge_unsent_delivery(monkeypatch):
    delivery = CrystalIndustrialDelivery(id="delivery", trigger_id="trigger", status="pending")
    trigger = CrystalIndustrialTrigger(id="trigger", integration_id="integration", sequence_id="1")
    db = SimpleNamespace(scalar=AsyncMock(return_value=delivery), commit=AsyncMock())
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "workspace_get", AsyncMock(side_effect=[trigger, object()]))
    with pytest.raises(HTTPException) as error:
        await service.acknowledge_delivery(db, user_id="user", delivery_id="delivery")
    assert error.value.status_code == 409
    db.commit.assert_not_awaited()
