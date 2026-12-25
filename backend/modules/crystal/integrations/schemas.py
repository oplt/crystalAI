from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class IndustrialIntegrationCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=128)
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


class IndustrialIntegrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    station_id: str | None
    name: str
    protocol: str
    endpoint: str
    node_mappings_json: dict[str, str]
    handshake_json: dict[str, Any]
    timeout_settings_json: dict[str, Any]
    status: str
    last_heartbeat_at: datetime | None
    last_tested_at: datetime | None
    last_error: str | None
    created_by_id: str
    created_at: datetime
    updated_at: datetime


class IndustrialTriggerResponse(BaseModel):
    id: str
    integration_id: str
    inspection_id: str | None
    sequence_id: str
    product_id: str | None
    batch_id: str | None
    status: str
    error_message: str | None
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
    acknowledged_at: datetime | None
    delivered_at: datetime | None
    created_at: datetime
