"""Validated contracts for versioned station calibration records."""

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CalibrationGeometry(BaseModel):
    """Pinhole-camera geometry needed for calibrated planar measurements."""

    model_config = ConfigDict(extra="forbid")

    focal_length_mm: float = Field(gt=0)
    pixel_size_mm: float = Field(gt=0)
    working_distance_mm: float = Field(gt=0)
    principal_point_px: list[float] = Field(min_length=2, max_length=2)
    distortion_coefficients: list[float] = Field(default_factory=list, max_length=14)
    image_width_px: int = Field(gt=0)
    image_height_px: int = Field(gt=0)


class CalibrationUncertainty(BaseModel):
    """Calibration uncertainty budget; values are propagated by measurement."""

    model_config = ConfigDict(extra="forbid")

    scale_factor: float = Field(ge=0, le=1)
    translation_mm: float = Field(ge=0)
    angular_deg: float = Field(ge=0)
    coverage_probability: float = Field(gt=0, le=1)


class CalibrationCreate(BaseModel):
    """Immutable calibration content supplied by an operator."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=128)
    station_id: str = Field(min_length=1, max_length=36)
    camera_id: str | None = Field(default=None, min_length=1, max_length=36)
    lens_id: str | None = Field(default=None, max_length=128)
    geometry: CalibrationGeometry
    uncertainty: CalibrationUncertainty
    notes: str | None = Field(default=None, max_length=2000)


class CalibrationApproval(BaseModel):
    """Approval decision; approver identity comes from authentication."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "rejected"] = "approved"
    notes: str | None = Field(default=None, max_length=2000)


class CalibrationRead(BaseModel):
    """Public calibration version and its integrity lineage."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: str
    version: str
    station_id: str
    camera_id: str | None = None
    lens_id: str | None = None
    geometry: dict[str, Any]
    uncertainty: dict[str, Any]
    status: str
    checksum: str
    notes: str | None = None
    approval_notes: str | None = None
    created_by_id: str
    approved_by_id: str | None = None
    created_at: datetime
    approved_at: datetime | None = None
    updated_at: datetime


def calibration_checksum(payload: dict[str, Any]) -> str:
    """Return a stable SHA-256 digest over calibration content.

    The client-supplied checksum is never trusted or included in the digest.
    Other fields, including the version and notes, are content-addressed.
    """

    content = {key: value for key, value in payload.items() if key != "checksum"}
    serialized = json.dumps(
        content,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()
