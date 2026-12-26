"""Hermetic tests for MQTT retry and durable result wire contracts."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from crystal_runtime.industrial import contracts
from crystal_runtime.industrial.handshake import IndustrialHandshake
from crystal_runtime.industrial.mqtt import IndustrialMqttConnector


class _ControlPlane:
    def __init__(self) -> None:
        self.submit_calls = 0
        self.ack_calls = 0
        self.failures: list[dict[str, Any]] = []
        self.broker_acks: list[dict[str, Any]] = []
        self.pending: list[dict[str, Any]] = []

    def submit_trigger(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.submit_calls += 1
        if self.submit_calls == 1:
            raise _TemporaryAPIError()
        return {"inspection_id": "inspection-1"}

    def report_broker_ack(self, delivery_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.broker_acks.append({"delivery_id": delivery_id, **payload})
        return {"status": "delivered"}

    def report_delivery_failure(self, delivery_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.failures.append({"delivery_id": delivery_id, **payload})
        return {"status": "pending"}

    def report_downstream_ack(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.ack_calls += 1
        if self.ack_calls == 1:
            raise _TemporaryAPIError()
        return {"status": "acknowledged"}

    def report_connection(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"status": "updated"}

    def pending_deliveries(self, limit: int = 10) -> list[dict[str, Any]]:
        return self.pending[:limit]


class _TemporaryAPIError(Exception):
    status_code = 503


class _ManualAckClient:
    def __init__(self) -> None:
        self.acknowledged: list[tuple[int, int]] = []
        self.disconnected = False

    def ack(self, message_id: int, qos: int) -> int:
        self.acknowledged.append((message_id, qos))
        return 0

    def disconnect(self) -> None:
        self.disconnected = True


def _connector(tmp_path: Path, control: _ControlPlane) -> IndustrialMqttConnector:
    config = contracts.IndustrialConnectorConfig(
        integration_id="integration",
        endpoint="mqtts://broker.example.test:8883",
        allowed_hosts={"broker.example.test"},
        ledger_dir=tmp_path,
        topics={
            "trigger_topic": "factory/trigger",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
            "ack_topic": "factory/ack",
        },
    )
    return IndustrialMqttConnector(
        config=config,
        control_plane=control,
        handshake=IndustrialHandshake(integration_id="integration"),
    )


def _trigger_payload() -> dict[str, Any]:
    issued_at = datetime.now(UTC)
    return {
        "schema_version": "1",
        "sequence_id": "sequence-1",
        "product_id": "product-1",
        "filename": "image.png",
        "content_type": "image/png",
        "image_base64": base64.b64encode(b"image").decode("ascii"),
        "issued_at": issued_at.isoformat(),
        "expires_at": (issued_at + timedelta(minutes=2)).isoformat(),
    }


def test_trigger_is_not_acked_until_idempotent_backend_submission_succeeds(tmp_path: Path) -> None:
    control = _ControlPlane()
    connector = _connector(tmp_path, control)
    client = _ManualAckClient()
    encoded = json.dumps(_trigger_payload()).encode()
    message = SimpleNamespace(topic="factory/trigger", payload=encoded, qos=1, mid=14, retain=False)

    connector._on_message(client, None, message)
    assert client.acknowledged == []
    assert client.disconnected
    assert not connector.handshake.record("sequence-1", "product-1").submitted

    client.disconnected = False
    connector._on_message(client, None, message)
    assert client.acknowledged == [(14, 1)]
    assert control.submit_calls == 2
    assert connector.handshake.record("sequence-1", "product-1").submitted


def test_failed_backend_downstream_ack_does_not_persist_local_ack(tmp_path: Path) -> None:
    control = _ControlPlane()
    handshake = IndustrialHandshake(integration_id="integration")
    trigger = contracts.IndustrialTriggerMessage.model_validate(_trigger_payload())
    handshake.observe_trigger(trigger)
    handshake.mark_submitted(trigger.sequence_id, "inspection-1", trigger.product_id)
    handshake.observe_result(
        contracts.IndustrialResultMessage(
            sequence_id=trigger.sequence_id,
            product_id=trigger.product_id,
            status="completed",
            decision="PASS",
            event_id=contracts.result_event_id_for("integration", trigger.sequence_id),
        )
    )
    handshake.record_broker_ack(trigger.sequence_id, "5", product_id=trigger.product_id)
    connector = IndustrialMqttConnector(
        config=_connector(tmp_path, control).config,
        control_plane=control,
        handshake=handshake,
    )

    ack = {
        "schema_version": "1",
        "sequence_id": trigger.sequence_id,
        "product_id": trigger.product_id,
    }
    assert connector._handle_ack(ack) is False
    assert handshake.record(trigger.sequence_id, trigger.product_id).acknowledged_at is None
    assert connector._handle_ack(ack) is True
    assert handshake.record(trigger.sequence_id, trigger.product_id).acknowledged_at is not None


def test_pending_result_uses_typed_payload_and_reports_broker_failure(tmp_path: Path) -> None:
    control = _ControlPlane()
    connector = _connector(tmp_path, control)
    connector._client = object()
    connector._connected.set()
    control.pending.append(
        {
            "id": "delivery-1",
            "sequence_id": "sequence-1",
            "product_id": "product-1",
            "result_topic": "factory/result",
            "attempt_count": 2,
            "payload_json": {
                "sequence_id": "sequence-1",
                "product_id": "product-1",
                "status": "completed",
                "decision": "PASS",
                "result": "PASS",
                "event_id": contracts.result_event_id_for("integration", "sequence-1"),
                "issued_at": datetime.now(UTC).isoformat(),
                "ready": True,
                "busy": False,
            },
        }
    )

    def failed_publish(topic: str, payload: bytes, *, qos: int) -> None:
        assert topic == "factory/result"
        assert qos == 1
        raise TimeoutError("no PUBACK")

    connector._publish = failed_publish  # type: ignore[method-assign]
    assert connector.deliver_pending() == 0
    assert control.failures == [
        {
            "delivery_id": "delivery-1",
            "error_type": "TimeoutError",
            "attempt_number": 3,
        }
    ]

    control.pending[0]["attempt_count"] = 3
    published_payloads: list[bytes] = []

    class _PublishInfo:
        rc = 0
        mid = 19

        def is_published(self) -> bool:
            return True

    def successful_publish(topic: str, payload: bytes, *, qos: int) -> _PublishInfo:
        assert topic == "factory/result"
        assert qos == 1
        published_payloads.append(payload)
        return _PublishInfo()

    connector._publish = successful_publish  # type: ignore[method-assign]
    assert connector.deliver_pending() == 1
    message = contracts.IndustrialResultMessage.model_validate_json(published_payloads[0])
    assert message.sequence_id == "sequence-1"
    assert message.product_id == "product-1"
    assert message.decision == "PASS"
    assert message.event_id == contracts.result_event_id_for("integration", "sequence-1")
    assert control.broker_acks[0]["qos"] == 1
