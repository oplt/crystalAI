from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse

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
    ) -> ConnectionTestResult: ...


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
        parsed = urlparse(endpoint)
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
    """Configuration checks only; no authenticated MQTT session is implemented."""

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
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"mqtt", "mqtts"} or not parsed.hostname:
            return ConnectionTestResult(False, "MQTT endpoint must use mqtt or mqtts.")
        if (
            parsed.scheme == "mqtts"
            and certificate_pem is not None
            and "BEGIN CERTIFICATE" not in certificate_pem
        ):
            return ConnectionTestResult(False, "Certificate PEM is invalid.")
        for key in ("trigger_topic", "result_topic", "heartbeat_topic"):
            if not node_mappings.get(key):
                return ConnectionTestResult(False, f"Missing MQTT mapping: {key}")
        return ConnectionTestResult(
            connected=False,
            message="Configuration validated; live MQTT connection is not implemented.",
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
        parsed = urlparse(endpoint)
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
