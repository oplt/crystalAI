"""Typed industrial MQTT payload, topic, QoS and endpoint policy contracts."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from crystal_runtime.exceptions import CrystalRuntimeError

SCHEMA_VERSION = "1"
MAX_TOPIC_LENGTH = 256
MAX_SEQUENCE_LENGTH = 128
MAX_CLOCK_SKEW_SECONDS = 300.0
DEFAULT_MAX_PAYLOAD_BYTES = 2 * 1024 * 1024
MAX_PAYLOAD_BYTES_LIMIT = 64 * 1024 * 1024
DEFAULT_TRIGGER_EXPIRY_SECONDS = 300
MAX_TRIGGER_EXPIRY_SECONDS = 86_400
_TOPIC_WILDCARDS = ("#", "+")


class IndustrialContractError(CrystalRuntimeError):
    """An industrial payload or policy contract violation."""


class PayloadTooLargeError(IndustrialContractError):
    """A MQTT payload exceeds the configured size limit."""


class TriggerDisposition(StrEnum):
    """Outcome of observing an inbound industrial trigger."""

    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    EXPIRED = "expired"
    OUT_OF_ORDER = "out_of_order"
    INVALID = "invalid"
    RETAINED = "retained"


class AckDisposition(StrEnum):
    """Outcome of observing a downstream acknowledgement."""

    ACKNOWLEDGED = "acknowledged"
    UNKNOWN_SEQUENCE = "unknown_sequence"
    WRONG_SEQUENCE = "wrong_sequence"
    NOT_PUBLISHED = "not_published"


def _validate_topic(value: str) -> str:
    if not value or len(value) > MAX_TOPIC_LENGTH:
        raise ValueError("MQTT topics must be 1-256 characters long")
    if value.startswith("$"):
        raise ValueError("MQTT topics must not use broker reserved prefixes")
    if any(wildcard in value for wildcard in _TOPIC_WILDCARDS):
        raise ValueError("MQTT topics must not contain wildcards")
    if value != value.strip() or " " in value:
        raise ValueError("MQTT topics must not contain whitespace")
    return value


class IndustrialTopics(BaseModel):
    """Exact industrial topics the connector may subscribe to or publish on."""

    model_config = ConfigDict(extra="forbid")

    trigger_topic: str
    result_topic: str
    heartbeat_topic: str
    ack_topic: str | None = None

    @field_validator("trigger_topic", "result_topic", "heartbeat_topic", "ack_topic")
    @classmethod
    def _validate_topics(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _validate_topic(value)

    @model_validator(mode="after")
    def _validate_distinct(self) -> IndustrialTopics:
        values = [self.trigger_topic, self.result_topic, self.heartbeat_topic]
        values.extend([self.ack_topic] if self.ack_topic else [])
        if len(set(values)) != len(values):
            raise ValueError("MQTT topics must be distinct")
        return self

    def inbound_topics(self) -> set[str]:
        topics = {self.trigger_topic}
        if self.ack_topic:
            topics.add(self.ack_topic)
        return topics


class IndustrialQoSPolicy(BaseModel):
    """Bounded QoS policy; exactly-once QoS 2 is intentionally unsupported."""

    model_config = ConfigDict(extra="forbid")

    subscribe_qos: Literal[1] = 1
    publish_qos: Literal[1] = 1
    max_inflight_messages: int = Field(default=20, ge=1, le=100)
    max_queued_messages: int = Field(default=100, ge=1, le=1000)


class IndustrialReconnectPolicy(BaseModel):
    """Bounded reconnect attempts with exponential, capped backoff."""

    model_config = ConfigDict(extra="forbid")

    max_attempts: int = Field(default=8, ge=0, le=100)
    initial_backoff_seconds: float = Field(default=0.5, ge=0.0, le=60.0)
    max_backoff_seconds: float = Field(default=8.0, ge=0.0, le=600.0)

    @model_validator(mode="after")
    def _validate_backoff_bounds(self) -> IndustrialReconnectPolicy:
        if self.max_backoff_seconds < self.initial_backoff_seconds:
            raise ValueError("maximum reconnect backoff must be at least the initial backoff")
        return self

    def backoff_seconds(self, attempt: int) -> float:
        bounded = max(0, int(attempt))
        return min(
            self.max_backoff_seconds,
            self.initial_backoff_seconds * (2**bounded),
        )


class IndustrialEndpoint(BaseModel):
    """A validated MQTT broker endpoint with host-allowlist enforcement."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=1024)

    @model_validator(mode="after")
    def _parse(self) -> IndustrialEndpoint:
        parsed = urlsplit(self.url)
        if parsed.scheme not in {"mqtt", "mqtts"} or not parsed.hostname:
            raise ValueError("Industrial MQTT endpoint must use mqtt or mqtts with a host")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Industrial MQTT endpoint must not embed credentials or fragments")
        if parsed.path not in {"", "/"}:
            raise ValueError("Industrial MQTT endpoint must not include a path")
        self._parsed_scheme = parsed.scheme
        self._parsed_host = parsed.hostname.lower()
        self._parsed_port = parsed.port or (8883 if parsed.scheme == "mqtts" else 1883)
        return self

    @property
    def host(self) -> str:
        return self._parsed_host

    @property
    def port(self) -> int:
        return self._parsed_port

    @property
    def secure(self) -> bool:
        return self._parsed_scheme == "mqtts"

    def validate_allowed_hosts(self, allowed_hosts: set[str]) -> None:
        allowed = {host.strip().lower() for host in allowed_hosts if str(host).strip()}
        if not allowed:
            raise IndustrialContractError("MQTT broker host allowlist is empty")
        if self.host not in allowed:
            raise IndustrialContractError(
                f"MQTT broker host '{self.host}' is not in the allowed endpoint hosts"
            )


class IndustrialTriggerMessage(BaseModel):
    """Typed PLC trigger payload with product-bound expiry identity."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"] = SCHEMA_VERSION
    sequence_id: str = Field(min_length=1, max_length=MAX_SEQUENCE_LENGTH)
    product_id: str | None = Field(default=None, min_length=1, max_length=128)
    batch_id: str | None = Field(default=None, min_length=1, max_length=128)
    filename: str | None = Field(default=None, min_length=1, max_length=256)
    content_type: str | None = Field(default=None, min_length=1, max_length=128)
    image_base64: str | None = Field(default=None, min_length=1)
    issued_at: datetime
    expires_at: datetime

    @field_validator("sequence_id")
    @classmethod
    def _validate_sequence(cls, value: str) -> str:
        if value != value.strip() or re.search(r"\s", value):
            raise ValueError("sequence_id must not contain whitespace")
        return value

    @model_validator(mode="after")
    def _validate_expiry_bounds(self) -> IndustrialTriggerMessage:
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at must be after issued_at")
        if self.issued_at > datetime.now(UTC) + timedelta(seconds=MAX_CLOCK_SKEW_SECONDS):
            raise ValueError("issued_at is too far in the future")
        return self

    @property
    def event_key(self) -> str:
        return event_key_for(self.product_id, self.sequence_id)

    def is_expired(self, now: datetime | None = None) -> bool:
        moment = now or datetime.now(UTC)
        return moment >= self.expires_at

    def to_trigger_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


class IndustrialResultMessage(BaseModel):
    """Final decision payload published to the industrial result topic."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"] = SCHEMA_VERSION
    sequence_id: str = Field(min_length=1, max_length=MAX_SEQUENCE_LENGTH)
    product_id: str | None = Field(default=None, min_length=1, max_length=128)
    status: Literal["queued", "completed", "failed"] = "completed"
    decision: Literal["PASS", "FAIL", "REVIEW", "ERROR"] | None = None
    error: str | None = Field(default=None, max_length=2000)
    inspection_id: str | None = Field(default=None, min_length=1, max_length=64)
    event_id: str = Field(min_length=1, max_length=128)
    issued_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class IndustrialAckMessage(BaseModel):
    """Downstream application acknowledgement keyed by trigger sequence."""

    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["1"] = SCHEMA_VERSION
    sequence_id: str = Field(min_length=1, max_length=MAX_SEQUENCE_LENGTH)
    product_id: str | None = Field(default=None, min_length=1, max_length=128)


class BrokerAcknowledgement(BaseModel):
    """Broker-level publish acknowledgement, separate from downstream ACKs."""

    broker_message_id: str = Field(min_length=1, max_length=128)
    delivered_at: datetime
    qos: Literal[1] = 1


class IndustrialConnectionReport(BaseModel):
    """Observed MQTT connectivity capability with failure details."""

    model_config = ConfigDict(extra="forbid")

    protocol: Literal["mqtt"] = "mqtt"
    connected: bool = False
    heartbeat: bool = False
    detail: str | None = Field(default=None, max_length=500)
    error_type: str | None = Field(default=None, max_length=128)

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


def event_key_for(product_id: str | None, sequence_id: str) -> str:
    """Stable product/sequence identity shared by triggers and their results."""
    canonical = f"{product_id or '*'}:{sequence_id}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def result_event_id_for(integration_id: str, sequence_id: str) -> str:
    """Stable backend delivery identity, distinct from product/sequence dedupe."""
    canonical = f"industrial-result:{integration_id}:{sequence_id}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def encode_payload(model: BaseModel) -> bytes:
    """Encode a typed industrial payload as bounded compact JSON."""
    return json.dumps(
        model.model_dump(mode="json", exclude_none=True),
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def encode_payload_dict(payload: dict[str, Any]) -> bytes:
    """Encode a plain mapping as bounded compact JSON."""
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def assert_payload_size(data: bytes, *, max_bytes: int) -> None:
    if len(data) > max_bytes:
        raise PayloadTooLargeError(
            f"Industrial MQTT payload of {len(data)} bytes exceeds the {max_bytes} byte limit"
        )


class IndustrialConnectorConfig(BaseModel):
    """Complete typed connector configuration supplied by the control plane."""

    model_config = ConfigDict(extra="ignore", arbitrary_types_allowed=True)

    integration_id: str = Field(min_length=1, max_length=64)
    station_id: str | None = Field(default=None, min_length=1, max_length=36)
    endpoint: str = Field(min_length=1, max_length=1024)
    topics: dict[str, str] | IndustrialTopics
    qos: dict[str, int] | IndustrialQoSPolicy = Field(default_factory=IndustrialQoSPolicy)
    reconnect: dict[str, float | int] | IndustrialReconnectPolicy = Field(
        default_factory=IndustrialReconnectPolicy
    )
    credentials: dict[str, str] = Field(default_factory=dict)
    ca_pem: str | None = Field(default=None, min_length=1)
    client_cert_pem: str | None = Field(default=None, min_length=1)
    client_key_pem: str | None = Field(default=None, min_length=1)
    allowed_hosts: set[str] | list[str] = Field(default_factory=set)
    allow_insecure_simulation: bool = False
    max_payload_bytes: int = Field(
        default=DEFAULT_MAX_PAYLOAD_BYTES, ge=1, le=MAX_PAYLOAD_BYTES_LIMIT
    )
    trigger_expiry_seconds: int = Field(
        default=DEFAULT_TRIGGER_EXPIRY_SECONDS, ge=1, le=MAX_TRIGGER_EXPIRY_SECONDS
    )
    heartbeat_interval_seconds: float = Field(default=5.0, gt=0.0, le=3600.0)
    poll_interval_seconds: float = Field(default=2.0, gt=0.0, le=600.0)
    ledger_dir: Path | None = None

    @model_validator(mode="after")
    def _normalize_nested_models(self) -> IndustrialConnectorConfig:
        if isinstance(self.topics, dict):
            object.__setattr__(self, "topics", IndustrialTopics.model_validate(self.topics))
        if isinstance(self.qos, dict):
            object.__setattr__(self, "qos", IndustrialQoSPolicy.model_validate(self.qos))
        if isinstance(self.reconnect, dict):
            object.__setattr__(
                self, "reconnect", IndustrialReconnectPolicy.model_validate(self.reconnect)
            )
        if isinstance(self.allowed_hosts, list):
            object.__setattr__(self, "allowed_hosts", set(self.allowed_hosts))
        return self

    @property
    def parsed_endpoint(self) -> IndustrialEndpoint:
        return IndustrialEndpoint(url=self.endpoint)

    def validate_endpoint_policy(self) -> IndustrialEndpoint:
        endpoint = self.parsed_endpoint
        endpoint.validate_allowed_hosts(set(self.allowed_hosts))
        if not endpoint.secure and not self.allow_insecure_simulation:
            raise IndustrialContractError(
                "Insecure MQTT requires the explicit simulation-only policy"
            )
        return endpoint
