"""Factory-local MQTT edge connector with bounded, validated connectivity.

The connector owns MQTT transport only: TLS/auth setup, exact-topic
subscriptions, payload-size limits, typed payload validation, bounded
reconnect/backoff, publishing of final decisions, and reporting of observed
broker acknowledgements. Business configuration, permissions and audit stay in
the backend control plane, which is also the durable source of truth for
inspection state.
"""

from __future__ import annotations

import json
import ssl
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from crystal_runtime.communication.api_client import RuntimeAPIClient
from crystal_runtime.exceptions import CrystalRuntimeError
from crystal_runtime.industrial import contracts
from crystal_runtime.industrial.contracts import (
    IndustrialConnectionReport,
    IndustrialConnectorConfig,
)
from crystal_runtime.industrial.handshake import IndustrialHandshake

CONNECT_TIMEOUT_SECONDS = 15.0
PUBLISH_ACK_TIMEOUT_SECONDS = 5.0
MAX_FAILURE_DETAILS = 50
STATUS_DISCONNECTED = "disconnected"
STATUS_CONNECTING = "connecting"
STATUS_CONNECTED = "connected"
STATUS_DEGRADED = "degraded"
STATUS_ERROR = "error"
TRIGGER_CAPTURE_CACHE_BYTES = 16 * 1024 * 1024
TRIGGER_CAPTURE_CACHE_ITEMS = 32


class IndustrialControlPlane(Protocol):
    """Backend control-plane port used by the factory-local connector."""

    def submit_trigger(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def pending_deliveries(self, limit: int = 10) -> list[dict[str, Any]]: ...

    def report_broker_ack(self, delivery_id: str, payload: dict[str, Any]) -> dict[str, Any]: ...

    def report_delivery_failure(
        self, delivery_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]: ...

    def report_downstream_ack(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def report_connection(self, payload: dict[str, Any]) -> dict[str, Any]: ...


class IndustrialHTTPControlPlane:
    """Authenticated control-plane adapter for industrial runtime calls."""

    def __init__(self, client: RuntimeAPIClient) -> None:
        self.client = client

    def get_industrial_config(self) -> dict[str, Any]:
        payload = self.client.get_json("/cameras/runtime/industrial/config")
        if not isinstance(payload, dict):
            raise CrystalRuntimeError("Industrial runtime config must be an object")
        return payload

    def submit_trigger(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.client.post_json("/cameras/runtime/industrial/trigger", payload)

    def pending_deliveries(self, limit: int = 10) -> list[dict[str, Any]]:
        payload = self.client.get_json(
            f"/cameras/runtime/industrial/deliveries?limit={max(1, min(int(limit), 100))}"
        )
        if not isinstance(payload, list):
            raise CrystalRuntimeError("Industrial pending deliveries must be a list")
        return payload

    def report_broker_ack(self, delivery_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        identifier = str(delivery_id).strip()
        if not identifier:
            raise CrystalRuntimeError("Industrial delivery id is required")
        return self.client.post_json(
            f"/cameras/runtime/industrial/deliveries/{identifier}/broker-ack", payload
        )

    def report_delivery_failure(self, delivery_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        identifier = str(delivery_id).strip()
        if not identifier:
            raise CrystalRuntimeError("Industrial delivery id is required")
        return self.client.post_json(
            f"/cameras/runtime/industrial/deliveries/{identifier}/failure", payload
        )

    def report_downstream_ack(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.client.post_json("/cameras/runtime/industrial/ack", payload)

    def report_connection(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.client.post_json("/cameras/runtime/industrial/connection", payload)


class IndustrialMqttConnector:
    """Bounded MQTT connectivity for one industrial integration."""

    def __init__(
        self,
        *,
        config: IndustrialConnectorConfig,
        control_plane: IndustrialControlPlane,
        handshake: IndustrialHandshake | None = None,
        publish_ack_timeout_seconds: float = PUBLISH_ACK_TIMEOUT_SECONDS,
        capture_trigger: Callable[[contracts.IndustrialTriggerMessage], dict[str, Any]]
        | None = None,
    ) -> None:
        if publish_ack_timeout_seconds <= 0:
            raise ValueError("publish acknowledgement timeout must be greater than zero")
        self.config = config
        self.control_plane = control_plane
        self.handshake = handshake or IndustrialHandshake(
            integration_id=config.integration_id,
            ledger_dir=Path(config.ledger_dir) if config.ledger_dir else None,
        )
        self.publish_ack_timeout_seconds = publish_ack_timeout_seconds
        self.capture_trigger = capture_trigger
        self._trigger_capture_cache: OrderedDict[str, tuple[dict[str, Any], int]] = OrderedDict()
        self._trigger_capture_cache_size = 0
        self.status = STATUS_DISCONNECTED
        self.last_error: str | None = None
        self._failure_details: list[str] = []
        self._client: mqtt.Client | None = None
        self._connected = threading.Event()
        self._connect_failure: str | None = None
        self._cert_files: list[Path] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._reconnect_attempts = 0

    # Observability -----------------------------------------------------

    def failure_details(self) -> list[str]:
        return list(self._failure_details)

    def _record_failure(self, detail: str) -> None:
        message = detail[:500]
        self._failure_details.append(message)
        if len(self._failure_details) > MAX_FAILURE_DETAILS:
            del self._failure_details[:-MAX_FAILURE_DETAILS]
        self.last_error = message

    # Client construction and connection --------------------------------

    def _build_client(self) -> mqtt.Client:
        endpoint = self.config.validate_endpoint_policy()
        client = mqtt.Client(
            CallbackAPIVersion.VERSION2,
            client_id=f"crystal-runtime-{self.config.integration_id[:24]}",
            protocol=mqtt.MQTTv311,
            clean_session=False,
        )
        if not hasattr(client, "manual_ack_set"):
            raise RuntimeError("Installed MQTT client does not support manual acknowledgements")
        client.manual_ack_set(True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        credentials = self.config.credentials or {}
        username = credentials.get("username")
        if username:
            client.username_pw_set(username, credentials.get("password"))
        reconnect = self.config.reconnect
        client.reconnect_delay_set(
            min_delay=int(max(1, reconnect.initial_backoff_seconds)),
            max_delay=int(max(1, reconnect.max_backoff_seconds)),
        )
        client.max_inflight_messages_set(self.config.qos.max_inflight_messages)
        client.max_queued_messages_set(self.config.qos.max_queued_messages)
        if endpoint.secure:
            context = ssl.create_default_context(
                cadata=self.config.ca_pem if self.config.ca_pem else None
            )
            self._load_client_certificate(context)
            client.tls_set_context(context)
        self._endpoint = endpoint
        return client

    def _load_client_certificate(self, context: ssl.SSLContext) -> None:
        cert_pem = self.config.client_cert_pem
        key_pem = self.config.client_key_pem
        if not cert_pem or not key_pem:
            return
        certificate = Path(tempfile.mkstemp(prefix="mqtt-cert-", suffix=".pem")[1])
        key = Path(tempfile.mkstemp(prefix="mqtt-key-", suffix=".pem")[1])
        certificate.write_text(cert_pem, encoding="utf-8")
        key.write_text(key_pem, encoding="utf-8")
        certificate.chmod(0o600)
        key.chmod(0o600)
        self._cert_files.extend([certificate, key])
        context.load_cert_chain(str(certificate), str(key))

    def connect(
        self, *, timeout_seconds: float = CONNECT_TIMEOUT_SECONDS
    ) -> IndustrialConnectionReport:
        report = self._connect_once(timeout_seconds=timeout_seconds)
        self._report_connection(report)
        return report

    def _connect_once(self, *, timeout_seconds: float) -> IndustrialConnectionReport:
        self.status = STATUS_CONNECTING
        self._connected.clear()
        self._connect_failure = None
        try:
            client = self._build_client()
        except Exception as exc:  # endpoint/TLS policy failures are terminal
            self.status = STATUS_ERROR
            self._record_failure(f"connector configuration rejected: {exc}")
            return IndustrialConnectionReport(
                connected=False,
                detail=f"connector configuration rejected: {exc}",
                error_type=type(exc).__name__,
            )
        self._client = client
        try:
            client.connect(self._endpoint.host, self._endpoint.port, keepalive=30)
        except Exception as exc:
            self.status = STATUS_ERROR
            self._record_failure(f"broker connection failed: {exc}")
            return IndustrialConnectionReport(
                connected=False,
                detail=f"broker connection failed: {exc}",
                error_type=type(exc).__name__,
            )
        client.loop_start()
        if not self._connected.wait(timeout_seconds):
            client.disconnect()
            client.loop_stop()
            self._client = None
            self.status = STATUS_ERROR
            detail = self._connect_failure or "broker did not complete the MQTT handshake"
            self._record_failure(detail)
            return IndustrialConnectionReport(
                connected=False, detail=detail, error_type="ConnectionRefused"
            )
        self._reconnect_attempts = 0
        self.status = STATUS_CONNECTED
        heartbeat_sent = self._publish_heartbeat_safe()
        return IndustrialConnectionReport(
            connected=True, heartbeat=heartbeat_sent, detail="MQTT broker connection established"
        )

    def disconnect(self) -> None:
        client = self._client
        self._connected.clear()
        self.status = STATUS_DISCONNECTED
        if client is not None:
            try:
                client.disconnect()
            finally:
                client.loop_stop()
        self._client = None

    # MQTT callbacks ----------------------------------------------------

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if getattr(reason_code, "is_failure", False):
            self._connect_failure = f"broker rejected the connection: {reason_code}"
            self.status = STATUS_ERROR
            return
        topics = self.config.topics
        subscriptions = [(topics.trigger_topic, self.config.qos.subscribe_qos)]
        if topics.ack_topic:
            subscriptions.append((topics.ack_topic, self.config.qos.subscribe_qos))
        client.subscribe(subscriptions)
        self._connected.set()
        self.status = STATUS_CONNECTED

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties) -> None:
        self._connected.clear()
        if self.status == STATUS_CONNECTED:
            self.status = STATUS_DISCONNECTED
        if getattr(reason_code, "is_failure", False):
            self._record_failure(f"broker disconnected: {reason_code}")

    def _on_message(self, client, _userdata, message) -> None:
        topics = self.config.topics
        if int(getattr(message, "qos", 0)) != 1:
            self._record_failure(f"ignored MQTT message with unreliable QoS on {message.topic}")
            return
        should_acknowledge = True
        if message.topic not in topics.inbound_topics():
            self._record_failure(f"ignored message on unexpected topic {message.topic}")
        else:
            payload = bytes(message.payload or b"")
            try:
                contracts.assert_payload_size(payload, max_bytes=self.config.max_payload_bytes)
                decoded = json.loads(payload.decode("utf-8"))
                if not isinstance(decoded, dict):
                    raise ValueError("payload must be a JSON object")
            except (UnicodeDecodeError, ValueError) as exc:
                self._record_failure(f"invalid MQTT payload on {message.topic}: {exc}")
            except contracts.PayloadTooLargeError as exc:
                self._record_failure(f"oversized MQTT payload on {message.topic}: {exc}")
            else:
                if message.topic == topics.trigger_topic:
                    should_acknowledge = self._handle_trigger(
                        decoded, retained=bool(getattr(message, "retain", False))
                    )
                elif topics.ack_topic and message.topic == topics.ack_topic:
                    should_acknowledge = self._handle_ack(decoded)
        if should_acknowledge:
            self._ack_message(client, message)
        else:
            # Withhold PUBACK; reconnecting persistent sessions let the broker redeliver.
            client.disconnect()

    def _ack_message(self, client, message) -> None:
        try:
            result = client.ack(message.mid, message.qos)
            if result != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError(f"MQTT manual acknowledgement failed with code {result}")
        except Exception as exc:
            self._record_failure(f"MQTT manual acknowledgement failed: {type(exc).__name__}: {exc}")
            client.disconnect()

    def _handle_trigger(self, data: dict[str, Any], *, retained: bool) -> bool:
        try:
            trigger = contracts.IndustrialTriggerMessage.model_validate(data)
        except ValueError as exc:
            self._record_failure(f"invalid trigger payload: {exc}")
            return True
        try:
            disposition = self.handshake.observe_trigger(trigger, retained=retained)
        except Exception as exc:
            self.status = STATUS_DEGRADED
            self._record_failure(f"trigger ledger acceptance failed: {type(exc).__name__}: {exc}")
            return False
        if disposition in {
            contracts.TriggerDisposition.RETAINED,
            contracts.TriggerDisposition.EXPIRED,
            contracts.TriggerDisposition.OUT_OF_ORDER,
            contracts.TriggerDisposition.INVALID,
        }:
            self._record_failure(
                f"trigger {trigger.sequence_id} ignored ({disposition.value}, retained={retained})"
            )
            return True
        try:
            response = self.control_plane.submit_trigger(self._trigger_payload(trigger))
        except Exception as exc:
            self.status = STATUS_DEGRADED
            self._record_failure(f"trigger submission failed: {type(exc).__name__}: {exc}")
            status_code = getattr(exc, "status_code", None)
            if status_code is not None and 400 <= int(status_code) < 500:
                return True
            return False
        inspection_id = None
        if isinstance(response, dict):
            inspection_id = response.get("inspection_id")
        try:
            self.handshake.mark_submitted(trigger.sequence_id, inspection_id, trigger.product_id)
        except Exception as exc:
            self.status = STATUS_DEGRADED
            self._record_failure(f"trigger ledger commit failed: {type(exc).__name__}: {exc}")
            return False
        return True

    def _trigger_payload(self, trigger: contracts.IndustrialTriggerMessage) -> dict[str, Any]:
        payload = trigger.to_trigger_payload()
        if self.capture_trigger is None:
            return payload

        cached = self._trigger_capture_cache.get(trigger.event_key)
        if cached is not None:
            self._trigger_capture_cache.move_to_end(trigger.event_key)
            payload.update(cached[0])
            return payload

        captured = self.capture_trigger(trigger)
        payload.update(captured)
        encoded = contracts.encode_payload_dict(payload)
        contracts.assert_payload_size(encoded, max_bytes=self.config.max_payload_bytes)
        if len(encoded) > TRIGGER_CAPTURE_CACHE_BYTES:
            raise contracts.PayloadTooLargeError(
                "Captured trigger exceeds the bounded duplicate-retry cache size"
            )
        while self._trigger_capture_cache and (
            len(self._trigger_capture_cache) >= TRIGGER_CAPTURE_CACHE_ITEMS
            or self._trigger_capture_cache_size + len(encoded) > TRIGGER_CAPTURE_CACHE_BYTES
        ):
            _key, (_value, size) = self._trigger_capture_cache.popitem(last=False)
            self._trigger_capture_cache_size -= size
        self._trigger_capture_cache[trigger.event_key] = (captured, len(encoded))
        self._trigger_capture_cache_size += len(encoded)
        return payload

    def _handle_ack(self, data: dict[str, Any]) -> bool:
        try:
            ack = contracts.IndustrialAckMessage.model_validate(data)
        except ValueError as exc:
            self._record_failure(f"invalid downstream acknowledgement: {exc}")
            return True
        disposition = self.handshake.observe_ack(ack, persist=False)
        if disposition != contracts.AckDisposition.ACKNOWLEDGED:
            self._record_failure(
                f"downstream acknowledgement {ack.sequence_id} ignored ({disposition.value})"
            )
            return True
        try:
            self.control_plane.report_downstream_ack(
                {"sequence_id": ack.sequence_id, "product_id": ack.product_id}
            )
        except Exception as exc:
            self.status = STATUS_DEGRADED
            self._record_failure(f"acknowledgement report failed: {type(exc).__name__}: {exc}")
            return False
        self.handshake.observe_ack(ack)
        return True

    # Publishing --------------------------------------------------------

    def _publish_heartbeat_safe(self) -> bool:
        try:
            self.publish_heartbeat()
        except Exception as exc:
            self._record_failure(f"heartbeat publish failed: {type(exc).__name__}: {exc}")
            return False
        return True

    def publish_heartbeat(self) -> None:
        payload = contracts.encode_payload_dict(
            {
                "schema_version": contracts.SCHEMA_VERSION,
                "integration_id": self.config.integration_id,
                "station_id": self.config.station_id,
                "status": self.status,
                "sent_at": datetime.now(UTC).isoformat(),
            }
        )
        contracts.assert_payload_size(payload, max_bytes=self.config.max_payload_bytes)
        self._publish(self.config.topics.heartbeat_topic, payload, qos=0)

    def deliver_pending(self, *, limit: int = 10) -> int:
        client = self._client
        if client is None or not self._connected.is_set():
            self._record_failure("result delivery skipped: broker connection is unavailable")
            return 0
        try:
            pending = self.control_plane.pending_deliveries(limit=limit)
        except Exception as exc:
            self.status = STATUS_DEGRADED
            self._record_failure(f"pending delivery fetch failed: {type(exc).__name__}: {exc}")
            return 0
        published = 0
        for item in pending:
            if not isinstance(item, dict):
                self._record_failure("pending delivery entry must be an object")
                continue
            delivery_id = str(item.get("id") or "").strip()
            sequence_id = str(item.get("sequence_id") or "").strip()
            payload_data = item.get("payload_json")
            if (
                not delivery_id
                or not sequence_id
                or not isinstance(payload_data, dict)
                or item.get("result_topic") != self.config.topics.result_topic
            ):
                self._record_failure("pending delivery entry is missing required fields")
                continue
            try:
                allowed_fields = set(contracts.IndustrialResultMessage.model_fields)
                legacy_fields = {"result", "batch_id", "ready", "busy", "ack_required"}
                extra_fields = set(payload_data) - allowed_fields - legacy_fields
                if extra_fields:
                    raise ValueError(
                        f"unknown result payload fields: {', '.join(sorted(extra_fields))}"
                    )
                result = contracts.IndustrialResultMessage.model_validate(
                    {key: value for key, value in payload_data.items() if key in allowed_fields}
                )
                if result.sequence_id != sequence_id or result.status not in {
                    "completed",
                    "failed",
                }:
                    raise ValueError("pending delivery identity or status is inconsistent")
                if result.event_id != contracts.result_event_id_for(
                    self.config.integration_id, sequence_id
                ):
                    raise ValueError("pending delivery event_id is inconsistent")
                if result.product_id != item.get("product_id"):
                    raise ValueError("pending delivery product identity is inconsistent")
                payload = contracts.encode_payload(result)
                contracts.assert_payload_size(payload, max_bytes=self.config.max_payload_bytes)
            except (ValueError, contracts.PayloadTooLargeError) as exc:
                self._record_failure(f"result payload for {sequence_id} rejected: {exc}")
                self._report_delivery_failure(
                    delivery_id,
                    type(exc).__name__,
                    attempt_number=int(item.get("attempt_count", 0)) + 1,
                )
                continue
            try:
                info = self._publish(
                    self.config.topics.result_topic, payload, qos=self.config.qos.publish_qos
                )
                self._await_publish_ack(info)
            except Exception as exc:
                self.status = STATUS_DEGRADED
                self._record_failure(
                    f"result publish for {sequence_id} failed: {type(exc).__name__}: {exc}"
                )
                self._report_delivery_failure(
                    delivery_id,
                    type(exc).__name__,
                    attempt_number=int(item.get("attempt_count", 0)) + 1,
                )
                continue
            broker_message_id = str(getattr(info, "mid", ""))
            if not broker_message_id:
                self._record_failure(f"result publish for {sequence_id} returned no message id")
                self._report_delivery_failure(
                    delivery_id,
                    "MissingBrokerMessageId",
                    attempt_number=int(item.get("attempt_count", 0)) + 1,
                )
                continue
            try:
                self.control_plane.report_broker_ack(
                    delivery_id, {"broker_message_id": broker_message_id, "qos": 1}
                )
            except Exception as exc:
                self.status = STATUS_DEGRADED
                self._record_failure(
                    f"broker acknowledgement report for {sequence_id} failed: "
                    f"{type(exc).__name__}: {exc}"
                )
                continue
            self.handshake.record_broker_ack(
                sequence_id, broker_message_id, product_id=result.product_id
            )
            published += 1
        return published

    def _report_delivery_failure(
        self, delivery_id: str, error_type: str, *, attempt_number: int
    ) -> None:
        try:
            self.control_plane.report_delivery_failure(
                delivery_id,
                {"error_type": error_type[:128], "attempt_number": attempt_number},
            )
        except Exception as exc:
            self._record_failure(f"delivery failure report failed: {type(exc).__name__}: {exc}")

    def _publish(self, topic: str, payload: bytes, *, qos: int):
        client = self._client
        if client is None or not self._connected.is_set():
            raise ConnectionError("broker connection is unavailable")
        return client.publish(topic, payload, qos=qos, retain=False)

    def _await_publish_ack(self, info) -> None:
        if getattr(info, "rc", mqtt.MQTT_ERR_SUCCESS) != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError("MQTT broker rejected the result publish")
        deadline = time.monotonic() + self.publish_ack_timeout_seconds
        while not info.is_published():
            if time.monotonic() >= deadline or not self._connected.is_set():
                raise TimeoutError("broker acknowledgement was not observed in time")
            time.sleep(0.02)

    # Background loop ---------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="crystal-industrial-mqtt", daemon=True
        )
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None
        self.disconnect()
        for path in self._cert_files:
            path.unlink(missing_ok=True)

    def _run(self) -> None:
        heartbeat_deadline = 0.0
        while not self._stop.is_set():
            if not self._connected.is_set():
                policy = self.config.reconnect
                if self._reconnect_attempts >= policy.max_attempts:
                    self.status = STATUS_DEGRADED
                    self._record_failure("bounded reconnect attempts exhausted")
                else:
                    backoff = policy.backoff_seconds(self._reconnect_attempts)
                    self._reconnect_attempts += 1
                    self._stop.wait(backoff)
                    if self._stop.is_set():
                        break
                    self._connect_once(timeout_seconds=CONNECT_TIMEOUT_SECONDS)
                    self._report_connection(self._current_report())
            else:
                self.deliver_pending()
            now = time.monotonic()
            if now >= heartbeat_deadline and self._connected.is_set():
                self._publish_heartbeat_safe()
                heartbeat_deadline = now + self.config.heartbeat_interval_seconds
            self._stop.wait(self.config.poll_interval_seconds)

    def _current_report(self) -> IndustrialConnectionReport:
        connected = self._connected.is_set()
        return IndustrialConnectionReport(
            connected=connected,
            detail=None if connected else (self.last_error or "broker connection unavailable"),
            error_type=None if connected else STATUS_ERROR,
        )

    def _report_connection(self, report: IndustrialConnectionReport) -> None:
        try:
            self.control_plane.report_connection(report.to_payload())
        except Exception as exc:
            self._record_failure(f"connection report failed: {type(exc).__name__}: {exc}")


IndustrialConnector = IndustrialMqttConnector
MqttIndustrialConnector = IndustrialMqttConnector

__all__ = [
    "IndustrialConnector",
    "IndustrialControlPlane",
    "IndustrialHTTPControlPlane",
    "IndustrialMqttConnector",
    "MqttIndustrialConnector",
]
