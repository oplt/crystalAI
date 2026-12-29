"""Protocol adapters for industrial integrations.

The backend owns configuration policy, permissions and audit. MQTT transport
itself is owned by the factory-local runtime connector, so the MQTT adapter
validates configuration and endpoint policy only; observed connectivity states
arrive from connector reports and are applied by the delivery module.
"""

from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from backend.core.config import settings
from backend.core.safe_http import (
    OutboundResolutionError,
    UnsafeTargetError,
    safe_post,
    validate_target,
)

HTTP_OK = 200
HTTP_MULTIPLE_CHOICES = 300
MQTT_TOPIC_KEYS = ("trigger_topic", "result_topic", "heartbeat_topic")
MQTT_OPTIONAL_TOPIC_KEYS = ("ack_topic",)
MQTT_TOPIC_MAX_LENGTH = 256


@dataclass(frozen=True)
class ConnectionTestResult:
    connected: bool
    message: str
    heartbeat: bool = False
    configuration_valid: bool = False


class IndustrialAdapter(Protocol):
    def test_connection(
        self,
        *,
        endpoint: str,
        node_mappings: dict,
        handshake: dict,
        credentials: dict,
        certificate_pem: str | None,
    ) -> ConnectionTestResult | Awaitable[ConnectionTestResult]: ...


def mqtt_allowed_hosts() -> set[str]:
    return {
        host.strip() for host in settings.INDUSTRIAL_MQTT_ALLOWED_HOSTS.split(",") if host.strip()
    }


def _mqtt_endpoint_policy(endpoint: str, handshake: dict) -> str | None:
    parsed = urlsplit(endpoint)
    if parsed.scheme not in {"mqtt", "mqtts"} or not parsed.hostname:
        return "MQTT endpoint must use mqtt or mqtts."
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return "MQTT endpoint must not embed credentials, query or fragment."
    if parsed.path not in {"", "/"}:
        return "MQTT endpoint must not include a path."
    allowed = mqtt_allowed_hosts()
    if settings.is_production and parsed.hostname.lower() not in allowed:
        return "MQTT broker host is not in the allowed endpoint allowlist."
    if parsed.scheme == "mqtt" and (
        settings.is_production or (handshake or {}).get("allow_insecure_simulation") is not True
    ):
        return "Insecure MQTT requires the explicit non-production simulation policy."
    return None


def _mqtt_topic_policy(node_mappings: dict) -> str | None:
    for key in MQTT_TOPIC_KEYS:
        topic = node_mappings.get(key)
        if not topic:
            return f"Missing MQTT mapping: {key}"
        if (
            len(topic) > MQTT_TOPIC_MAX_LENGTH
            or "#" in topic
            or "+" in topic
            or topic.startswith("$")
        ):
            return f"MQTT mapping {key} must be a bounded literal topic."
    for key in MQTT_OPTIONAL_TOPIC_KEYS:
        topic = node_mappings.get(key)
        if topic and ("#" in topic or "+" in topic):
            return f"MQTT mapping {key} must be a bounded literal topic."
    return None


def _mqtt_qos_policy(handshake: dict) -> str | None:
    settings_map = handshake or {}
    qos = settings_map.get("qos")
    qos = qos if isinstance(qos, dict) else {}
    for key in ("publish_qos", "subscribe_qos"):
        value = qos.get(key, settings_map.get(key, 1))
        if type(value) is not int or value != 1:
            return "Industrial MQTT trigger and result messages require QoS 1."
    return None


class OpcUaAdapter:
    """Configuration checks only; no authenticated OPC UA session is implemented."""

    def test_connection(self, **kwargs) -> ConnectionTestResult:
        return self.validate_configuration(**kwargs)

    def validate_configuration(
        self,
        *,
        endpoint: str,
        node_mappings: dict,
        handshake: dict,
        credentials: dict,
        certificate_pem: str | None,
    ) -> ConnectionTestResult:
        _ = handshake, credentials
        parsed = urlsplit(endpoint)
        if parsed.scheme != "opc.tcp" or not parsed.hostname:
            return ConnectionTestResult(False, "OPC UA endpoint must use opc.tcp.")
        required = {"trigger", "ready", "busy", "result", "ack"}
        missing = sorted(required.difference(node_mappings))
        if missing:
            return ConnectionTestResult(
                False, f"Missing OPC UA node mappings: {', '.join(missing)}"
            )
        if certificate_pem is not None and "BEGIN CERTIFICATE" not in certificate_pem:
            return ConnectionTestResult(False, "Certificate PEM is invalid.")
        return ConnectionTestResult(
            connected=False,
            message="Configuration validated; live OPC UA connection is not implemented.",
            configuration_valid=True,
        )


class MqttAdapter:
    """Configuration and endpoint policy checks; transport lives in the runtime."""

    def test_connection(self, **kwargs) -> ConnectionTestResult:
        return self.validate_configuration(**kwargs)

    def validate_configuration(
        self,
        *,
        endpoint: str,
        node_mappings: dict,
        handshake: dict,
        credentials: dict,
        certificate_pem: str | None,
    ) -> ConnectionTestResult:
        _ = credentials
        if (policy_error := _mqtt_endpoint_policy(endpoint, handshake)) is not None:
            return ConnectionTestResult(False, policy_error)
        if (topic_error := _mqtt_topic_policy(node_mappings)) is not None:
            return ConnectionTestResult(False, topic_error)
        if (qos_error := _mqtt_qos_policy(handshake)) is not None:
            return ConnectionTestResult(False, qos_error)
        if (
            urlsplit(endpoint).scheme == "mqtts"
            and certificate_pem is not None
            and "BEGIN CERTIFICATE" not in certificate_pem
        ):
            return ConnectionTestResult(False, "Certificate PEM is invalid.")
        return ConnectionTestResult(
            connected=False,
            message=(
                "Configuration validated; live MQTT connectivity is owned by the "
                "factory-local runtime connector and is reported from broker observations."
            ),
            configuration_valid=True,
        )


class WebhookAdapter:
    async def test_connection(
        self,
        *,
        endpoint: str,
        node_mappings: dict,
        handshake: dict,
        credentials: dict,
        certificate_pem: str | None,
    ) -> ConnectionTestResult:
        _ = node_mappings, handshake, credentials, certificate_pem
        parsed = urlsplit(endpoint)
        if parsed.scheme != "https" or not parsed.hostname:
            return ConnectionTestResult(False, "Webhook endpoint must use HTTPS.")
        try:
            await validate_target(
                endpoint,
                allowed_hosts=set(settings.WEBHOOK_ALLOWED_HOSTS.split(",")),
                require_allowlist=settings.is_production,
            )
            status_code = await safe_post(
                endpoint,
                content=b'{"event":"crystal.connection_test","heartbeat":true}',
                headers={"Content-Type": "application/json"},
                allowed_hosts=set(settings.WEBHOOK_ALLOWED_HOSTS.split(",")),
                require_allowlist=settings.is_production,
            )
            return ConnectionTestResult(
                HTTP_OK <= status_code < HTTP_MULTIPLE_CHOICES,
                "Webhook connection test succeeded."
                if HTTP_OK <= status_code < HTTP_MULTIPLE_CHOICES
                else f"Webhook returned HTTP {status_code}.",
                heartbeat=HTTP_OK <= status_code < HTTP_MULTIPLE_CHOICES,
            )
        except (UnsafeTargetError, OutboundResolutionError, httpx.HTTPError, TimeoutError) as exc:
            return ConnectionTestResult(
                False, f"Webhook connection test failed: {type(exc).__name__}"
            )


def get_adapter(protocol: str) -> IndustrialAdapter:
    if protocol == "opcua":
        return OpcUaAdapter()
    if protocol == "mqtt":
        return MqttAdapter()
    return WebhookAdapter()
