"""Broker-versus-downstream acknowledgement and expiry state transitions."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.integrations import delivery as delivery_state
from backend.modules.crystal.integrations import service
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
)
from fastapi import HTTPException


def _integration(**overrides):
    values = dict(
        id="integration",
        protocol="mqtt",
        endpoint="mqtt://broker.local:1883",
        station_id="station",
        node_mappings_json={
            "trigger_topic": "factory/trigger",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
            "ack_topic": "factory/ack",
        },
        handshake_json={"qos": {"publish_qos": 1, "subscribe_qos": 1}},
        timeout_settings_json={"trigger_expiry_seconds": 60},
        encrypted_credentials=None,
        certificate_pem=None,
        status="error",
        capability_json={},
        last_report_at=None,
        last_error=None,
        created_by_id="user",
    )
    values.update(overrides)
    return CrystalIndustrialIntegration(**values)


def _trigger(**overrides):
    values = dict(
        id="trigger",
        integration_id="integration",
        sequence_id="seq-1",
        product_id="product-a",
        request_fingerprint="f" * 64,
        status="completed",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    values.update(overrides)
    return CrystalIndustrialTrigger(**values)


def _delivery(**overrides):
    values = dict(
        id="delivery",
        trigger_id="trigger",
        delivery_key="integration:seq-1",
        payload_json={
            "sequence_id": "seq-1",
            "product_id": "product-a",
            "status": "completed",
            "result": "PASS",
        },
        status="pending",
        attempt_count=0,
    )
    values.update(overrides)
    return CrystalIndustrialDelivery(**values)


class _FakeRepo:
    def __init__(self, *, integration, trigger, delivery) -> None:
        self.integration = integration
        self.trigger = trigger
        self.delivery = delivery
        self.pending_calls: list[tuple[str, int]] = []

    async def find_station_integration(self, *, station_id, protocol):
        assert station_id == "station" and protocol == "mqtt"
        return self.integration

    async def get_delivery(self, delivery_id, *, for_update=False):
        return self.delivery if delivery_id == self.delivery.id else None

    async def get_trigger(self, trigger_id):
        return self.trigger if trigger_id == self.trigger.id else None

    async def find_delivery_by_key(self, *, integration_id, sequence_id, for_update=False):
        if integration_id != self.integration.id:
            return None
        payload_sequence = (self.delivery.payload_json or {}).get("sequence_id")
        if sequence_id == self.trigger.sequence_id and payload_sequence == sequence_id:
            return self.delivery
        if sequence_id == self.trigger.sequence_id:
            return self.delivery
        return None

    async def find_sequence_trigger(self, *, integration_id, sequence_id):
        return self.trigger if sequence_id == self.trigger.sequence_id else None

    async def list_pending_deliveries(self, integration_id, *, limit=100):
        self.pending_calls.append((integration_id, limit))
        return [self.delivery]


def _db():
    return SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), refresh=AsyncMock())


@pytest.mark.asyncio
async def test_broker_ack_marks_delivered_without_acknowledging(monkeypatch):
    integration = _integration()
    trigger = _trigger()
    delivery = _delivery()
    repo = _FakeRepo(integration=integration, trigger=trigger, delivery=delivery)
    monkeypatch.setattr(service, "IndustrialRepository", lambda _db: repo)
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    db = _db()

    delivered = await service.runtime_broker_ack(
        db,
        user_id="user",
        station_id="station",
        delivery_id="delivery",
        payload=SimpleNamespace(broker_message_id="mid-9"),
    )
    assert delivered.status == "delivered"
    assert delivered.broker_message_id == "mid-9"
    assert delivered.broker_acked_at is not None
    assert delivered.delivered_at is not None
    assert delivered.acknowledged_at is None

    delivered.attempt_count = 3
    repeat = await service.runtime_broker_ack(
        db,
        user_id="user",
        station_id="station",
        delivery_id="delivery",
        payload=SimpleNamespace(broker_message_id="mid-9"),
    )
    assert repeat.status == "delivered"
    with pytest.raises(HTTPException) as error:
        await service.runtime_broker_ack(
            db,
            user_id="user",
            station_id="station",
            delivery_id="delivery",
            payload=SimpleNamespace(broker_message_id="mid-10"),
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_downstream_ack_requires_matching_delivered_sequence(monkeypatch):
    integration = _integration()
    trigger = _trigger()
    delivery = _delivery()
    repo = _FakeRepo(integration=integration, trigger=trigger, delivery=delivery)
    monkeypatch.setattr(service, "IndustrialRepository", lambda _db: repo)
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    db = _db()

    with pytest.raises(HTTPException) as error:
        await service.runtime_acknowledge(
            db,
            user_id="user",
            station_id="station",
            payload=SimpleNamespace(sequence_id="seq-other", product_id=None),
        )
    assert error.value.status_code == 409

    with pytest.raises(HTTPException) as error:
        await service.runtime_acknowledge(
            db,
            user_id="user",
            station_id="station",
            payload=SimpleNamespace(sequence_id="seq-1", product_id="product-b"),
        )
    assert error.value.status_code == 409

    with pytest.raises(HTTPException) as error:
        await service.runtime_acknowledge(
            db,
            user_id="user",
            station_id="station",
            payload=SimpleNamespace(sequence_id="seq-1", product_id="product-a"),
        )
    assert error.value.status_code == 409
    assert delivery.status == "pending"

    delivery.status = "delivered"
    delivery.delivered_at = datetime.now(UTC)
    delivery.broker_acked_at = datetime.now(UTC)
    acknowledged = await service.runtime_acknowledge(
        db,
        user_id="user",
        station_id="station",
        payload=SimpleNamespace(sequence_id="seq-1", product_id="product-a"),
    )
    assert acknowledged.status == "acknowledged"
    assert acknowledged.acknowledged_at is not None


@pytest.mark.asyncio
async def test_pending_deliveries_expose_durable_payload_and_topic(monkeypatch):
    integration = _integration()
    trigger = _trigger()
    delivery = _delivery()
    repo = _FakeRepo(integration=integration, trigger=trigger, delivery=delivery)
    monkeypatch.setattr(service, "IndustrialRepository", lambda _db: repo)
    db = _db()
    items = await service.runtime_pending_deliveries(db, station_id="station", limit=5)
    assert [item.id for item in items] == ["delivery"]
    assert items[0].sequence_id == "seq-1"
    assert items[0].result_topic == "factory/result"
    assert items[0].payload_json["result"] == "PASS"
    assert repo.pending_calls == [("integration", 5)]


@pytest.mark.asyncio
async def test_publish_pending_results_separates_broker_and_downstream_ack():
    integration = _integration()
    trigger = _trigger()
    delivery = _delivery()
    repo = _FakeRepo(integration=integration, trigger=trigger, delivery=delivery)
    db = _db()

    class FailingPublisher:
        def publish_result(self, *, topic, qos, payload):
            raise TimeoutError("broker unavailable before publish")

    published = await delivery_state.publish_pending_results(
        db,
        repo,
        integration,
        FailingPublisher(),
        result_topic="factory/result",
        publish_qos=1,
    )
    assert published == 0
    assert delivery.status == "pending"
    assert delivery.attempt_count == 1
    assert delivery.last_error and "TimeoutError" in delivery.last_error

    class AckingPublisher:
        def publish_result(self, *, topic, qos, payload):
            assert topic == "factory/result"
            assert qos == 1
            assert b"seq-1" in payload
            return delivery_state.BrokerAcknowledgement(
                broker_message_id="mid-7",
                acknowledged_at=datetime.now(UTC),
            )

    published = await delivery_state.publish_pending_results(
        db,
        repo,
        integration,
        AckingPublisher(),
        result_topic="factory/result",
        publish_qos=1,
    )
    assert published == 1
    assert delivery.status == "delivered"
    assert delivery.broker_message_id == "mid-7"
    assert delivery.broker_acked_at is not None
    assert delivery.acknowledged_at is None


def test_trigger_expiry_policy_rejects_stale_and_caps_requested_expiry():
    before = datetime.now(UTC)
    issued = before - timedelta(minutes=10)
    with pytest.raises(HTTPException) as error:
        delivery_state.resolve_trigger_expiry(
            timeout_settings={"trigger_expiry_seconds": 30},
            issued_at=issued,
            expires_at=None,
        )
    assert error.value.status_code == 409

    current_issued = datetime.now(UTC)
    _, expires = delivery_state.resolve_trigger_expiry(
        timeout_settings={"trigger_expiry_seconds": 30},
        issued_at=current_issued,
        expires_at=current_issued + timedelta(hours=1),
    )
    assert expires == current_issued + timedelta(seconds=30)
    assert not delivery_state.trigger_is_expired(_trigger(expires_at=expires))

    stale = _trigger(expires_at=before - timedelta(seconds=1))
    assert delivery_state.trigger_is_expired(stale)
    fresh = _trigger(expires_at=datetime.now(UTC) + timedelta(seconds=60))
    assert not delivery_state.trigger_is_expired(fresh)

    with pytest.raises(HTTPException) as error:
        delivery_state.resolve_trigger_expiry_seconds({"trigger_expiry_seconds": 0})
    assert error.value.status_code == 422
    assert delivery_state.resolve_trigger_expiry_seconds({}) == (
        delivery_state.DEFAULT_TRIGGER_EXPIRY_SECONDS
    )
