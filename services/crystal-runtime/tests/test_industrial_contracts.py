"""Typed industrial MQTT payload, topic, QoS and endpoint policy contracts."""

from datetime import UTC, datetime, timedelta

import pytest

from crystal_runtime.industrial import contracts


def _trigger(**overrides):
    now = datetime.now(UTC)
    payload = {
        "schema_version": "1",
        "sequence_id": "seq-7",
        "product_id": "product-a",
        "batch_id": "batch-1",
        "issued_at": now,
        "expires_at": now + timedelta(seconds=30),
        "filename": "part.png",
        "content_type": "image/png",
    }
    payload.update(overrides)
    return contracts.IndustrialTriggerMessage.model_validate(payload)


def test_trigger_contract_requires_expiry_after_issue() -> None:
    now = datetime.now(UTC)
    with pytest.raises(ValueError):
        contracts.IndustrialTriggerMessage.model_validate(
            {
                "sequence_id": "seq-1",
                "issued_at": now,
                "expires_at": now - timedelta(seconds=1),
            }
        )


def test_trigger_rejects_future_issued_at_beyond_skew() -> None:
    with pytest.raises(ValueError):
        _trigger(issued_at=datetime.now(UTC) + timedelta(seconds=600))


def test_trigger_expiry_and_stable_identity() -> None:
    now = datetime.now(UTC)
    trigger = _trigger(expires_at=now + timedelta(seconds=5))
    assert not trigger.is_expired(now)
    assert trigger.is_expired(now + timedelta(seconds=6))
    assert trigger.event_key == _trigger().event_key
    assert trigger.event_key != _trigger(sequence_id="seq-8").event_key


def test_result_and_ack_messages_round_trip() -> None:
    result = contracts.IndustrialResultMessage(
        sequence_id="seq-7",
        product_id="product-a",
        status="completed",
        decision="PASS",
        inspection_id="inspection-1",
        event_id="event-1",
        issued_at=datetime.now(UTC),
    )
    encoded = contracts.encode_payload(result)
    decoded = contracts.IndustrialResultMessage.model_validate_json(encoded)
    assert decoded.sequence_id == "seq-7"

    ack = contracts.IndustrialAckMessage.model_validate(
        {"sequence_id": "seq-7", "product_id": "product-a"}
    )
    assert ack.sequence_id == "seq-7"


def test_ack_message_requires_sequence_identity() -> None:
    with pytest.raises(ValueError):
        contracts.IndustrialAckMessage.model_validate({"product_id": "product-a"})


def test_topics_reject_wildcards_and_duplicates() -> None:
    with pytest.raises(ValueError):
        contracts.IndustrialTopics(
            trigger_topic="factory/trigger/#",
            result_topic="factory/result",
            heartbeat_topic="factory/heartbeat",
        )
    with pytest.raises(ValueError):
        contracts.IndustrialTopics(
            trigger_topic="factory/trigger",
            result_topic="factory/trigger",
            heartbeat_topic="factory/heartbeat",
        )
    topics = contracts.IndustrialTopics(
        trigger_topic="factory/trigger",
        result_topic="factory/result",
        heartbeat_topic="factory/heartbeat",
        ack_topic="factory/ack",
    )
    assert topics.inbound_topics() == {"factory/trigger", "factory/ack"}


def test_qos_policy_bounds() -> None:
    assert contracts.IndustrialQoSPolicy(subscribe_qos=1, publish_qos=1).publish_qos == 1
    with pytest.raises(ValueError):
        contracts.IndustrialQoSPolicy(subscribe_qos=2)
    with pytest.raises(ValueError):
        contracts.IndustrialQoSPolicy(publish_qos=2)


def test_reconnect_backoff_is_bounded() -> None:
    policy = contracts.IndustrialReconnectPolicy(
        max_attempts=4,
        initial_backoff_seconds=0.5,
        max_backoff_seconds=4.0,
    )
    assert policy.backoff_seconds(0) == 0.5
    assert policy.backoff_seconds(1) == 1.0
    assert policy.backoff_seconds(10) == 4.0
    with pytest.raises(ValueError):
        contracts.IndustrialReconnectPolicy(max_backoff_seconds=0.1)


def test_endpoint_policy_restricts_schemes_userinfo_and_hosts() -> None:
    with pytest.raises(ValueError):
        contracts.IndustrialEndpoint(url="http://broker.local:1883")
    with pytest.raises(ValueError):
        contracts.IndustrialEndpoint(url="mqtt://user:pass@broker.local:1883")

    endpoint = contracts.IndustrialEndpoint(url="mqtts://broker.local")
    assert endpoint.secure
    assert endpoint.port == 8883
    endpoint.validate_allowed_hosts({"broker.local"})
    with pytest.raises(contracts.IndustrialContractError):
        endpoint.validate_allowed_hosts({"other.local"})
    with pytest.raises(contracts.IndustrialContractError):
        contracts.IndustrialEndpoint(url="mqtt://127.0.0.1:1884").validate_allowed_hosts(set())


def test_payload_size_limit_is_enforced_before_use() -> None:
    with pytest.raises(contracts.PayloadTooLargeError):
        contracts.assert_payload_size(b"x" * 11, max_bytes=10)
    contracts.assert_payload_size(b"x" * 10, max_bytes=10)


def test_connector_config_aggregates_policy() -> None:
    config = contracts.IndustrialConnectorConfig(
        integration_id="integration",
        station_id="station",
        endpoint="mqtt://127.0.0.1:1883",
        topics={
            "trigger_topic": "factory/trigger",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
            "ack_topic": "factory/ack",
        },
        allowed_hosts={"127.0.0.1"},
        allow_insecure_simulation=True,
    )
    assert config.qos.publish_qos == 1
    assert config.max_payload_bytes > 0
    assert config.trigger_expiry_seconds > 0
    with pytest.raises(ValueError):
        contracts.IndustrialConnectorConfig(
            integration_id="integration",
            station_id="station",
            endpoint="mqtt://127.0.0.1:1883",
            topics={"trigger_topic": "factory/trigger"},
        )
    with pytest.raises(contracts.IndustrialContractError, match="simulation-only"):
        contracts.IndustrialConnectorConfig(
            integration_id="integration",
            endpoint="mqtt://127.0.0.1:1883",
            topics={
                "trigger_topic": "factory/trigger",
                "result_topic": "factory/result",
                "heartbeat_topic": "factory/heartbeat",
            },
            allowed_hosts={"127.0.0.1"},
        ).validate_endpoint_policy()
