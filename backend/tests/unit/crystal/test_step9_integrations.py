from backend.modules.crystal.integrations.adapters import (
    MqttAdapter,
    OpcUaAdapter,
)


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

    assert result.connected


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

    assert result.connected


def test_mqtt_adapter_rejects_missing_mapping() -> None:
    result = MqttAdapter().test_connection(
        endpoint="mqtt://broker.local:1883",
        node_mappings={"trigger_topic": "factory/trigger"},
        handshake={},
        credentials={},
        certificate_pem=None,
    )

    assert not result.connected
