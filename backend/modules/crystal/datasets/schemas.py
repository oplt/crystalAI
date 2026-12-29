from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    license: dict[str, Any] = Field(default_factory=dict)


class DatasetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None
    license_json: dict[str, Any] = Field(default_factory=dict)
    created_by_id: str
    created_at: datetime
    updated_at: datetime


class DatasetClassCreate(BaseModel):
    class_id: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=128)
    color: str | None = Field(default=None, max_length=16)


class DatasetClassResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    dataset_id: str
    class_id: int
    name: str
    color: str | None
    created_at: datetime


class DatasetAnnotation(BaseModel):
    class_id: int = Field(ge=0)
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)


class DatasetItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    dataset_id: str
    inspection_id: str | None
    filename: str
    storage_key: str
    checksum: str
    content_type: str
    size_bytes: int
    width: int | None
    height: int | None
    sequence_key: str | None
    split: str | None
    annotations_json: list[dict[str, Any]]
    annotation_format: str
    created_by_id: str
    created_at: datetime


class DatasetVersionCreate(BaseModel):
    split_policy: Literal["group_hash", "preserve_source"] = "group_hash"
    version: str = Field(min_length=1, max_length=64)
    train_ratio: float = Field(default=0.70, gt=0.0, lt=1.0)
    validation_ratio: float = Field(default=0.15, gt=0.0, lt=1.0)
    test_ratio: float = Field(default=0.15, gt=0.0, lt=1.0)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)


class DatasetVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    dataset_id: str
    version: str
    status: str
    manifest_json: dict[str, Any]
    checksum: str
    validation_error: str | None
    train_count: int
    validation_count: int
    test_count: int
    created_by_id: str
    published_by_id: str | None
    created_at: datetime
    published_at: datetime | None
