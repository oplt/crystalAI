from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.modules.crystal.integrations.delivery import has_recent_connector_report

MAX_IMAGE_BASE64_LENGTH = 4 * ((100 * 1024 * 1024 + 2) // 3) + 16


class IndustrialIntegrationCreate(BaseModel):
    station_id: str | None = Field(default=None, min_length=1, max_length=36)
    name: str = Field(min_length=1, max_length=128)
    protocol: str = Field(pattern="^(opcua|mqtt|webhook)$")
    endpoint: str = Field(min_length=1, max_length=1024)
    node_mappings: dict[str, str] = Field(default_factory=dict)
    handshake: dict[str, Any] = Field(default_factory=dict)
    timeout_settings: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, str] = Field(default_factory=dict)
    certificate_pem: str | None = Field(default=None, max_length=64 * 1024)


class IndustrialIntegrationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    station_id: str | None = Field(default=None, min_length=1, max_length=36)
    endpoint: str | None = Field(default=None, min_length=1, max_length=1024)
    node_mappings: dict[str, str] | None = None
    handshake: dict[str, Any] | None = None
    timeout_settings: dict[str, Any] | None = None
    credentials: dict[str, str] | None = None
    certificate_pem: str | None = None


class IndustrialCapability(BaseModel):
    """Observed integration capability reported by the owning connector."""

    model_config = ConfigDict(extra="forbid")

    protocol: Literal["mqtt", "opcua", "webhook"]
    live_connection_supported: bool = False
    connected: bool = False
    heartbeat: bool = False
    detail: str | None = Field(default=None, max_length=500)
    failure_detail: str | None = Field(default=None, max_length=500)
    error_type: str | None = Field(default=None, max_length=128)
    reported_by: Literal["runtime_connector", "configuration_test"] = "runtime_connector"
    reported_at: datetime | None = None


class IndustrialIntegrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    station_id: str | None
    name: str
    protocol: str
    endpoint: str
    node_mappings_json: dict[str, str]
    handshake_json: dict[str, Any]
    timeout_settings_json: dict[str, Any]
    status: str
    capability_json: dict[str, Any] = Field(default_factory=dict)
    last_heartbeat_at: datetime | None
    last_tested_at: datetime | None
    last_report_at: datetime | None
    last_error: str | None
    created_by_id: str
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def show_only_evidenced_connection(self) -> "IndustrialIntegrationResponse":
        if self.status != "connected":
            return self
        capability = self.capability_json
        if self.protocol == "mqtt":
            if not has_recent_connector_report(self):
                self.status = "degraded"
        elif self.protocol == "webhook" and not (
            self.last_tested_at is not None
            and capability.get("reported_by") == "configuration_test"
            and capability.get("connected") is True
        ):
            self.status = "config_valid"
        return self


class IndustrialTriggerResponse(BaseModel):
    id: str
    integration_id: str
    inspection_id: str | None
    sequence_id: str
    product_id: str | None
    batch_id: str | None
    status: str
    error_message: str | None
    expires_at: datetime | None = None
    created_at: datetime


class IndustrialDeliveryResponse(BaseModel):
    id: str
    trigger_id: str
    delivery_key: str
    payload_json: dict[str, Any]
    status: str
    attempt_count: int
    next_attempt_at: datetime | None
    last_error: str | None
    broker_message_id: str | None = None
    broker_acked_at: datetime | None = None
    acknowledged_at: datetime | None
    ack_source: Literal["manual", "downstream"] | None = None
    acknowledged_by_id: str | None = None
    ack_reason: str | None = None
    delivered_at: datetime | None
    created_at: datetime


class IndustrialManualAckRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class IndustrialRuntimeConfigResponse(BaseModel):
    """Connector configuration handed to the authenticated runtime connector."""

    integration_id: str
    station_id: str | None = None
    endpoint: str
    topics: dict[str, str]
    qos: dict[str, int]
    reconnect: dict[str, float | int]
    credentials: dict[str, str] = Field(default_factory=dict)
    allow_insecure_simulation: bool = False
    ca_pem: str | None = None
    client_cert_pem: str | None = None
    client_key_pem: str | None = None
    allowed_hosts: list[str] = Field(default_factory=list)
    max_payload_bytes: int = Field(gt=0)
    trigger_expiry_seconds: int = Field(gt=0)
    heartbeat_interval_seconds: float = Field(gt=0.0)
    poll_interval_seconds: float = Field(gt=0.0)


class IndustrialConnectionReportRequest(BaseModel):
    """Runtime-reported observed MQTT connectivity with failure details."""

    protocol: Literal["mqtt"] = "mqtt"
    connected: bool = False
    heartbeat: bool = False
    detail: str | None = Field(default=None, max_length=500)
    error_type: str | None = Field(default=None, max_length=128)


class IndustrialPendingDelivery(BaseModel):
    """Durable pending result delivery handed to the runtime connector."""

    id: str
    sequence_id: str
    product_id: str | None = None
    delivery_key: str
    result_topic: str
    payload_json: dict[str, Any]
    attempt_count: int = 0


class IndustrialBrokerAckRequest(BaseModel):
    """Broker-level publish acknowledgement for one durable delivery."""

    broker_message_id: str = Field(min_length=1, max_length=128)
    qos: Literal[1] = 1


class IndustrialDeliveryFailureRequest(BaseModel):
    """Sanitized result-publish failure reported by the edge connector."""

    error_type: str = Field(min_length=1, max_length=128)
    attempt_number: int = Field(ge=1, le=1000)


class IndustrialDownstreamAckRequest(BaseModel):
    """Downstream application acknowledgement keyed by trigger sequence."""

    sequence_id: str = Field(min_length=1, max_length=128)
    product_id: str | None = Field(default=None, min_length=1, max_length=128)


class IndustrialRuntimeTriggerRequest(BaseModel):
    """Typed trigger payload submitted by the factory-local MQTT connector."""

    schema_version: str = Field(default="1", pattern="^1$")
    sequence_id: str = Field(min_length=1, max_length=128)
    product_id: str | None = Field(default=None, min_length=1, max_length=128)
    batch_id: str | None = Field(default=None, min_length=1, max_length=128)
    filename: str | None = Field(default=None, min_length=1, max_length=256)
    content_type: str | None = Field(default=None, min_length=1, max_length=128)
    image_base64: str | None = Field(default=None, min_length=1, max_length=MAX_IMAGE_BASE64_LENGTH)
    camera_id: str | None = Field(default=None, min_length=1, max_length=128)
    captured_at: datetime | None = None
    acquisition_started_at: datetime | None = None
    acquisition_ended_at: datetime | None = None
    frame_number: int | None = Field(default=None, ge=0)
    source_generation: int | None = Field(default=None, ge=0)
    issued_at: datetime | None = None
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def validate_capture_metadata(self) -> "IndustrialRuntimeTriggerRequest":
        capture_values = (
            self.camera_id,
            self.captured_at,
            self.acquisition_started_at,
            self.acquisition_ended_at,
            self.frame_number,
        )
        if any(value is not None for value in capture_values):
            if not all(value is not None for value in capture_values):
                raise ValueError("Camera capture metadata must be supplied as a complete set.")
            if self.issued_at is None or self.expires_at is None:
                raise ValueError("Camera capture metadata requires trigger issue and expiry times.")
        if (
            self.acquisition_started_at is not None
            and self.acquisition_ended_at is not None
            and self.captured_at is not None
            and not (self.acquisition_started_at <= self.captured_at <= self.acquisition_ended_at)
        ):
            raise ValueError("captured_at must be within the acquisition window.")
        for value in (
            self.captured_at,
            self.acquisition_started_at,
            self.acquisition_ended_at,
            self.issued_at,
            self.expires_at,
        ):
            if value is not None and value.utcoffset() is None:
                raise ValueError("Trigger and camera timestamps must include a timezone.")
        if (
            self.acquisition_started_at is not None
            and self.issued_at is not None
            and self.acquisition_started_at < self.issued_at
        ):
            raise ValueError("Camera acquisition must start after the trigger is issued.")
        if (
            self.acquisition_ended_at is not None
            and self.expires_at is not None
            and self.acquisition_ended_at > self.expires_at
        ):
            raise ValueError("Camera acquisition must finish before the trigger expires.")
        return self

    @property
    def effective_content_type(self) -> str:
        return self.content_type or "image/png"

    @property
    def effective_filename(self) -> str:
        return self.filename or "industrial-trigger.png"
