"""Pydantic schemas for Crystal model registry."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator


class CrystalModelCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    task_type: str = Field(default="object_detection", min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=2000)
    license: dict[str, Any] = Field(default_factory=dict)


class CrystalModelVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    model_id: str
    version: str
    format: str
    storage_key: str
    checksum: str
    metadata_json: dict[str, Any]
    status: str
    validation_error: str | None
    created_by_id: str
    approved_by_id: str | None
    approved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CrystalModelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    task_type: str
    description: str | None
    license_json: dict[str, Any] = Field(default_factory=dict)
    created_by_id: str
    created_at: datetime
    updated_at: datetime


class CrystalModelDetailResponse(CrystalModelResponse):
    versions: list[CrystalModelVersionResponse] = Field(default_factory=list)


class ModelInferenceMetadata(BaseModel):
    """Validated inference options accepted from model metadata."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["onnx", "mock"] = "onnx"
    model_id: str | None = Field(default=None, min_length=1)
    input_name: str | None = Field(default=None, min_length=1)
    output_name: str | None = Field(default=None, min_length=1)
    input_width: int | None = Field(default=None, gt=0)
    input_height: int | None = Field(default=None, gt=0)
    output_format: Literal["yolo_v8", "yolo_v5", "nms_free"] = "yolo_v8"
    output_layout: Literal["auto", "chw", "hwc"] = "auto"
    class_names: list[str] = Field(default_factory=list)
    normalized_boxes: StrictBool = False
    resize_strategy: Literal["letterbox", "stretch", "crop"] = "letterbox"
    mean: tuple[float, float, float] = (0.0, 0.0, 0.0)
    std: tuple[float, float, float] = (255.0, 255.0, 255.0)
    confidence_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    iou_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    max_detections: int | None = Field(default=None, gt=0)

    @field_validator("std")
    @classmethod
    def _validate_std(cls, value: tuple[float, float, float]) -> tuple[float, float, float]:
        if any(item <= 0 for item in value):
            raise ValueError("std values must be positive.")
        return value


def parse_model_inference_metadata(
    value: dict[str, Any], *, allow_mock: bool = False
) -> dict[str, Any]:
    """Validate and normalize inference metadata for persistence or execution."""
    metadata = ModelInferenceMetadata.model_validate(value)
    if metadata.provider == "mock" and not allow_mock:
        raise ValueError("mock inference requires explicit test opt-in.")
    return metadata.model_dump(mode="json", exclude_unset=True)
