from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class TrainingJobCreate(BaseModel):
    dataset_version_id: str = Field(min_length=1, max_length=36)
    model_id: str | None = Field(default=None, min_length=1, max_length=36)
    name: str = Field(min_length=1, max_length=128)
    provider: str = Field(default="local", pattern="^(local|external)$")
    epochs: int = Field(default=50, ge=1, le=1000)
    batch_size: int = Field(default=16, ge=1, le=1024)
    image_size: int = Field(default=640, ge=32, le=4096)
    learning_rate: float = Field(default=0.001, gt=0.0, le=1.0)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    config: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    timeout_seconds: int = Field(default=1800, ge=60, le=86400)
    max_items: int = Field(default=10000, ge=1, le=100000)


class TrainingJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    dataset_version_id: str
    model_id: str | None
    model_version_id: str | None
    name: str
    provider: str
    status: str
    config_json: dict[str, Any]
    progress: float
    current_epoch: int
    total_epochs: int
    metrics_json: dict[str, Any]
    logs_json: list[str]
    export_storage_key: str | None
    export_checksum: str | None
    portable_export_json: dict[str, Any]
    error_message: str | None
    cancel_requested: bool
    created_by_id: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    dataset_checksum: str | None
    dataset_snapshot_json: dict[str, Any] = Field(default_factory=dict)
    evaluation_json: dict[str, Any] = Field(default_factory=dict)
    dependency_versions_json: dict[str, Any] = Field(default_factory=dict)
    seed: int = 42
    timeout_seconds: int = 1800
    max_items: int = 10000
