"""Disposable-broker MQTT connector behavior tests.

These tests run only when Docker is available to provide a disposable MQTT
broker; they are skipped otherwise so focused runs stay hermetic.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from crystal_runtime.industrial import contracts
from crystal_runtime.industrial.handshake import IndustrialHandshake
from crystal_runtime.industrial.mqtt import IndustrialMqttConnector

DOCKER = shutil.which("docker")
BROKER_IMAGE = "eclipse-mosquitto:2"
POLL_SECONDS = 0.05


def _docker_available() -> bool:
    if not DOCKER:
        return False
    try:
        subprocess.run(
            [DOCKER, "info"],
            check=True,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return True


pytestmark = pytest.mark.skipif(
    not _docker_available(),
    reason="Docker with a disposable MQTT broker is required for these tests",
)


class FakeControlPlane:
    def __init__(self) -> None:
        self.submitted: list[dict[str, Any]] = []
        self.trigger_outcomes: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
        self.broker_acks: list[dict[str, Any]] = []
        self.delivery_failures: list[dict[str, Any]] = []
        self.downstream_acks: list[dict[str, Any]] = []
        self.connection_reports: list[dict[str, Any]] = []
        self.pending: list[dict[str, Any]] = []

    def submit_trigger(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = (str(payload.get("product_id") or ""), str(payload["sequence_id"]))
        previous = self.trigger_outcomes.get(key)
        if previous is not None:
            original, response = previous
            if original != payload:
                error = RuntimeError("sequence fingerprint conflict")
                error.status_code = 409
                raise error
            return response
        self.submitted.append(payload)
        response = {"inspection_id": f"inspection-{len(self.submitted)}", "status": "queued"}
        self.trigger_outcomes[key] = (dict(payload), response)
        return response

    def report_broker_ack(self, delivery_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.broker_acks.append({"delivery_id": delivery_id, **payload})
        return {"status": "delivered"}

    def report_delivery_failure(self, delivery_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.delivery_failures.append({"delivery_id": delivery_id, **payload})
        return {"status": "pending"}

    def report_downstream_ack(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.downstream_acks.append(payload)
        return {"status": "acknowledged"}

    def report_connection(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.connection_reports.append(payload)
        return {"status": "updated"}

    def pending_deliveries(self, limit: int = 10) -> list[dict[str, Any]]:
        return self.pending[:limit]


class _Broker:
    def __init__(
        self,
        name: str,
        config_dir: Path,
        port: int,
        probe_credentials: tuple[str, str] | None = None,
    ) -> None:
        self.name = name
        self.config_dir = config_dir
        self.port = port
        self.probe_credentials = probe_credentials
        self.container: str | None = None

    def start(
        self, *, wait: bool = True, read_only: bool = True, auto_remove: bool = True
    ) -> None:
        volume = f"{self.config_dir}:/mosquitto/config"
        if read_only:
            volume += ":ro"
        command = [DOCKER, "run", "-d"]
        if auto_remove:
            command.append("--rm")
        command.extend(
            [
                "--name",
                self.name,
                "-p",
                f"127.0.0.1:{self.port}:1883",
                "-v",
                volume,
                BROKER_IMAGE,
            ]
        )
        subprocess.run(command, check=True, capture_output=True, timeout=120)
        self.container = self.name
        if wait:
            self.wait_ready()

    def wait_ready(self, timeout: float = 60.0) -> None:
        command = [
            DOCKER,
            "exec",
            self.name,
            "mosquitto_pub",
            "-h",
            "127.0.0.1",
            "-t",
            "ready",
            "-m",
            "1",
        ]
        if self.probe_credentials is not None:
            username, password = self.probe_credentials
            command.extend(["-u", username, "-P", password])
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=5,
            )
            if result.returncode == 0:
                return
            time.sleep(0.2)
        logs = subprocess.run(
            [DOCKER, "logs", self.name], capture_output=True, text=True, timeout=5
        )
        raise RuntimeError(
            "Disposable MQTT broker did not become ready: "
            f"{logs.stdout}\n{logs.stderr}"
        )

    def stop(self) -> None:
        subprocess.run([DOCKER, "rm", "-f", self.name], capture_output=True, timeout=60)
        self.container = None

    def pause(self) -> None:
        subprocess.run([DOCKER, "pause", self.name], capture_output=True, timeout=60)

    def unpause(self) -> None:
        subprocess.run([DOCKER, "unpause", self.name], capture_output=True, timeout=60)

    def reload(self) -> None:
        subprocess.run([DOCKER, "kill", "-s", "HUP", self.name], capture_output=True, timeout=60)

    def set_credentials(self, username: str, password: str) -> None:
        subprocess.run(
            [
                DOCKER,
                "exec",
                self.name,
                "mosquitto_passwd",
                "-b",
                "/mosquitto/config/passwd",
                username,
                password,
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        self.reload()


def _anonymous_config(directory: Path) -> None:
    (directory / "mosquitto.conf").write_text(
        "listener 1883\nallow_anonymous true\n",
        encoding="utf-8",
    )


def _auth_config(directory: Path) -> None:
    (directory / "mosquitto.conf").write_text(
        "listener 1883\nallow_anonymous false\npassword_file /mosquitto/config/passwd\n",
        encoding="utf-8",
    )


@pytest.fixture(scope="module")
def broker(tmp_path_factory: pytest.TempPathFactory) -> _Broker:
    subprocess.run([DOCKER, "pull", BROKER_IMAGE], check=True, capture_output=True, timeout=600)
    directory = tmp_path_factory.mktemp("mosquitto")
    _anonymous_config(directory)
    instance = _Broker(f"crystal-mqtt-{uuid4().hex[:10]}", directory, 11883)
    instance.start()
    yield instance
    instance.stop()


@pytest.fixture(scope="module")
def auth_broker() -> _Broker:
    subprocess.run([DOCKER, "pull", BROKER_IMAGE], check=True, capture_output=True, timeout=600)
    directory = Path(tempfile.mkdtemp(prefix="crystal-mqtt-auth-", dir="/tmp"))
    directory.chmod(0o755)
    _auth_config(directory)
    subprocess.run(
        [
            DOCKER,
            "run",
            "--rm",
            "--entrypoint",
            "mosquitto_passwd",
            "-v",
            f"{directory}:/mosquitto/config",
            BROKER_IMAGE,
            "-c",
            "-b",
            "/mosquitto/config/passwd",
            "mqtt-user",
            "right-pass",
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    subprocess.run(
        [
            DOCKER,
            "run",
            "--rm",
            "--entrypoint",
            "chmod",
            "-v",
            f"{directory}:/mosquitto/config",
            BROKER_IMAGE,
            "644",
            "/mosquitto/config/passwd",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    instance = _Broker(
        f"crystal-mqtt-auth-{uuid4().hex[:10]}",
        directory,
        11884,
        probe_credentials=("mqtt-user", "right-pass"),
    )
    instance.start(wait=False, auto_remove=False)
    try:
        instance.wait_ready(timeout=10.0)
        yield instance
    finally:
        instance.stop()
        shutil.rmtree(directory)


def _publisher(broker: _Broker, *, username: str | None = None, password: str | None = None):
    import paho.mqtt.client as mqtt  # noqa: PLC0415

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"test-{uuid4().hex[:8]}")
    if username:
        client.username_pw_set(username, password)
    client.connect("127.0.0.1", broker.port, keepalive=30)
    client.loop_start()
    return client


def _config(broker: _Broker, ledger_dir: Path, **overrides: Any):
    payload = {
        "integration_id": "integration",
        "station_id": "station",
        "endpoint": f"mqtt://127.0.0.1:{broker.port}",
        "topics": {
            "trigger_topic": "factory/trigger",
            "result_topic": "factory/result",
            "heartbeat_topic": "factory/heartbeat",
            "ack_topic": "factory/ack",
        },
        "allowed_hosts": {"127.0.0.1"},
        "allow_insecure_simulation": True,
        "ledger_dir": str(ledger_dir),
        "reconnect": {
            "max_attempts": 3,
            "initial_backoff_seconds": 0.05,
            "max_backoff_seconds": 0.2,
        },
    }
    payload.update(overrides)
    return contracts.IndustrialConnectorConfig.model_validate(payload)


def _trigger_payload(
    sequence: str, product: str, *, ttl: float = 300, issued_ago: float = 0.0
) -> dict[str, Any]:
    now = datetime.now(UTC) - timedelta(seconds=issued_ago)
    return {
        "schema_version": "1",
        "sequence_id": sequence,
        "product_id": product,
        "batch_id": "batch-1",
        "filename": "part.png",
        "content_type": "image/png",
        "image_base64": base64.b64encode(b"payload").decode("ascii"),
        "issued_at": now.isoformat(),
        "expires_at": (now + timedelta(seconds=ttl)).isoformat(),
    }


def _wait_for(predicate, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(POLL_SECONDS)
    raise AssertionError("Timed out waiting for the MQTT connector")


def test_connector_connects_and_reports_capability(broker: _Broker, tmp_path: Path) -> None:
    control = FakeControlPlane()
    connector = IndustrialMqttConnector(
        config=_config(broker, tmp_path / "ledger-a"),
        control_plane=control,
    )
    report = connector.connect(timeout_seconds=10.0)
    try:
        assert report.connected
        assert report.protocol == "mqtt"
        assert connector.status == "connected"
        assert control.connection_reports[-1]["connected"] is True
        connector.publish_heartbeat()
    finally:
        connector.disconnect()


def test_wrong_credentials_never_report_connected(auth_broker: _Broker, tmp_path: Path) -> None:
    control = FakeControlPlane()
    connector = IndustrialMqttConnector(
        config=_config(
            auth_broker,
            tmp_path / "ledger-b",
            credentials={"username": "mqtt-user", "password": "wrong-pass"},
        ),
        control_plane=control,
    )
    report = connector.connect(timeout_seconds=8.0)
    connector.disconnect()
    assert not report.connected
    assert report.detail
    assert connector.status != "connected"
    assert control.connection_reports[-1]["connected"] is False
    assert control.connection_reports[-1]["detail"]


def test_duplicate_and_out_of_order_triggers_submit_once(broker: _Broker, tmp_path: Path) -> None:
    control = FakeControlPlane()
    ledger = tmp_path / "ledger-c"
    connector = IndustrialMqttConnector(config=_config(broker, ledger), control_plane=control)
    connector.connect(timeout_seconds=10.0)
    publisher = _publisher(broker)
    try:
        payload = _trigger_payload("20", "product-a")
        publisher.publish("factory/trigger", json.dumps(payload), qos=1)
        publisher.publish("factory/trigger", json.dumps(payload), qos=1)
        publisher.publish("factory/trigger", json.dumps(_trigger_payload("19", "product-a")), qos=1)
        _wait_for(lambda: len(control.submitted) == 1)
        assert control.submitted[0]["sequence_id"] == "20"
    finally:
        publisher.disconnect()
        publisher.loop_stop()
        connector.disconnect()
    assert (
        connector.handshake.observe_trigger(
            contracts.IndustrialTriggerMessage.model_validate(payload)
        )
        == contracts.TriggerDisposition.DUPLICATE
    )


def test_retained_expired_trigger_and_restart_do_not_actuate(
    broker: _Broker, tmp_path: Path
) -> None:
    publisher = _publisher(broker)
    stale = json.dumps(_trigger_payload("30", "product-a", ttl=60, issued_ago=180))
    publisher.publish("factory/trigger", stale, qos=1, retain=True)
    time.sleep(0.5)
    publisher.disconnect()
    publisher.loop_stop()

    control = FakeControlPlane()
    ledger = tmp_path / "ledger-d"
    connector = IndustrialMqttConnector(config=_config(broker, ledger), control_plane=control)
    connector.connect(timeout_seconds=10.0)
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if connector.failure_details():
                break
            time.sleep(POLL_SECONDS)
        assert not control.submitted
        assert connector.handshake.record("30").state == "expired"
    finally:
        connector.disconnect()

    restarted = IndustrialMqttConnector(
        config=_config(broker, ledger), control_plane=FakeControlPlane()
    )
    restarted.connect(timeout_seconds=10.0)
    try:
        assert restarted.handshake.submitted_sequences() == []
    finally:
        restarted.disconnect()
        clear = _publisher(broker)
        clear.publish("factory/trigger", b"", qos=1, retain=True)
        time.sleep(0.3)
        clear.disconnect()
        clear.loop_stop()


def test_publish_result_records_broker_ack_before_downstream_ack(
    broker: _Broker, tmp_path: Path
) -> None:
    control = FakeControlPlane()
    handshake = IndustrialHandshake(integration_id="integration")
    connector = IndustrialMqttConnector(
        config=_config(broker, tmp_path / "ledger-e"),
        control_plane=control,
        handshake=handshake,
    )
    connector.connect(timeout_seconds=10.0)
    subscriber = _publisher(broker)
    received: list[bytes] = []

    def _on_message(_client, _userdata, message) -> None:
        received.append(message.payload)

    subscriber.on_message = _on_message
    subscriber.subscribe("factory/result", qos=1)
    try:
        handshake.observe_trigger(
            contracts.IndustrialTriggerMessage.model_validate(_trigger_payload("40", "product-a"))
        )
        handshake.mark_submitted("40", "inspection-40")
        handshake.observe_result(
            contracts.IndustrialResultMessage(
                sequence_id="40",
                product_id="product-a",
                status="completed",
                decision="PASS",
                inspection_id="inspection-40",
                event_id="event-40",
                issued_at=datetime.now(UTC),
            )
        )
        control.pending.append(
            {
                "id": "delivery-40",
                "sequence_id": "40",
                "product_id": "product-a",
                "result_topic": "factory/result",
                "payload_json": {
                    "sequence_id": "40",
                    "product_id": "product-a",
                    "status": "completed",
                    "decision": "PASS",
                    "result": "PASS",
                    "event_id": contracts.result_event_id_for("integration", "40"),
                    "issued_at": datetime.now(UTC).isoformat(),
                },
            }
        )
        assert connector.deliver_pending() == 1
        _wait_for(lambda: bool(received))
        assert json.loads(received[-1])["sequence_id"] == "40"
        assert control.broker_acks[0]["delivery_id"] == "delivery-40"
        assert control.broker_acks[0]["broker_message_id"]
        record = handshake.record("40")
        assert record.broker_acked_at is not None
        assert record.acknowledged_at is None
        assert record.state == "published"
    finally:
        subscriber.disconnect()
        subscriber.loop_stop()
        connector.disconnect()


def test_disconnect_before_publish_leaves_result_pending(broker: _Broker, tmp_path: Path) -> None:
    control = FakeControlPlane()
    handshake = IndustrialHandshake(integration_id="integration")
    connector = IndustrialMqttConnector(
        config=_config(broker, tmp_path / "ledger-f"),
        control_plane=control,
        handshake=handshake,
    )
    connector.connect(timeout_seconds=10.0)
    handshake.observe_trigger(
        contracts.IndustrialTriggerMessage.model_validate(_trigger_payload("50", "product-a"))
    )
    handshake.mark_submitted("50", "inspection-50")
    handshake.observe_result(
        contracts.IndustrialResultMessage(
            sequence_id="50",
            product_id="product-a",
            status="completed",
            decision="PASS",
            inspection_id="inspection-50",
            event_id="event-50",
            issued_at=datetime.now(UTC),
        )
    )
    control.pending.append(
        {
            "id": "delivery-50",
            "sequence_id": "50",
            "product_id": "product-a",
            "result_topic": "factory/result",
            "payload_json": {
                "sequence_id": "50",
                "product_id": "product-a",
                "status": "completed",
                "decision": "PASS",
                "event_id": contracts.result_event_id_for("integration", "50"),
                "issued_at": datetime.now(UTC).isoformat(),
            },
        }
    )
    broker.pause()
    try:
        assert connector.deliver_pending() == 0
        assert control.broker_acks == []
        record = handshake.record("50")
        assert record.broker_acked_at is None
        assert record.state != "published"
    finally:
        broker.unpause()
        time.sleep(0.5)
        assert connector.deliver_pending() == 1
        assert control.broker_acks, "republish after reconnect must record the broker ack"
        assert handshake.record("50").state == "published"
        connector.disconnect()


def test_oversized_result_payload_is_never_published(broker: _Broker, tmp_path: Path) -> None:
    control = FakeControlPlane()
    handshake = IndustrialHandshake(integration_id="integration")
    config = _config(broker, tmp_path / "ledger-g", max_payload_bytes=64)
    connector = IndustrialMqttConnector(config=config, control_plane=control, handshake=handshake)
    connector.connect(timeout_seconds=10.0)
    try:
        handshake.observe_trigger(
            contracts.IndustrialTriggerMessage.model_validate(_trigger_payload("60", "product-a"))
        )
        handshake.mark_submitted("60", "inspection-60")
        control.pending.append(
            {
                "id": "delivery-60",
                "sequence_id": "60",
                "product_id": "product-a",
                "result_topic": "factory/result",
                "payload_json": {
                    "sequence_id": "60",
                    "product_id": "product-a",
                    "status": "completed",
                    "decision": "PASS",
                    "event_id": contracts.result_event_id_for("integration", "60"),
                    "issued_at": datetime.now(UTC).isoformat(),
                    "blob": "x" * 512,
                },
            }
        )
        assert connector.deliver_pending() == 0
        assert control.broker_acks == []
        assert handshake.record("60").state != "published"
        assert connector.failure_details()
    finally:
        connector.disconnect()


def test_downstream_ack_requires_matching_published_sequence(
    broker: _Broker, tmp_path: Path
) -> None:
    control = FakeControlPlane()
    handshake = IndustrialHandshake(integration_id="integration")
    connector = IndustrialMqttConnector(
        config=_config(broker, tmp_path / "ledger-h"),
        control_plane=control,
        handshake=handshake,
    )
    connector.connect(timeout_seconds=10.0)
    publisher = _publisher(broker)
    try:
        handshake.observe_trigger(
            contracts.IndustrialTriggerMessage.model_validate(_trigger_payload("70", "product-a"))
        )
        handshake.mark_submitted("70", "inspection-70")
        handshake.observe_result(
            contracts.IndustrialResultMessage(
                sequence_id="70",
                product_id="product-a",
                status="completed",
                decision="PASS",
                inspection_id="inspection-70",
                event_id="event-70",
                issued_at=datetime.now(UTC),
            )
        )
        control.pending.append(
            {
                "id": "delivery-70",
                "sequence_id": "70",
                "product_id": "product-a",
                "result_topic": "factory/result",
                "payload_json": {
                    "sequence_id": "70",
                    "product_id": "product-a",
                    "status": "completed",
                    "decision": "PASS",
                    "event_id": contracts.result_event_id_for("integration", "70"),
                    "issued_at": datetime.now(UTC).isoformat(),
                },
            }
        )
        assert connector.deliver_pending() == 1

        publisher.publish(
            "factory/ack", json.dumps({"schema_version": "1", "sequence_id": "99"}), qos=1
        )
        publisher.publish(
            "factory/ack",
            json.dumps(
                {
                    "schema_version": "1",
                    "sequence_id": "70",
                    "product_id": "product-b",
                }
            ),
            qos=1,
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and len(connector.failure_details()) < 2:
            time.sleep(POLL_SECONDS)
        assert control.downstream_acks == []

        publisher.publish(
            "factory/ack",
            json.dumps({"schema_version": "1", "sequence_id": "70", "product_id": "product-a"}),
            qos=1,
        )
        _wait_for(lambda: len(control.downstream_acks) == 1)
        assert control.downstream_acks[0]["sequence_id"] == "70"
        assert handshake.record("70").acknowledged_at is not None
    finally:
        publisher.disconnect()
        publisher.loop_stop()
        connector.disconnect()
