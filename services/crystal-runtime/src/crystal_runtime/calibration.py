"""Typed, checksummed calibration snapshots for standalone runtime stages."""

import hashlib
import hmac
import json
import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from crystal_runtime.exceptions import CalibrationError


class CalibrationGeometry(BaseModel):
    """Pinhole geometry for a fronto-parallel planar measurement plane."""

    model_config = ConfigDict(extra="forbid")

    focal_length_mm: float = Field(gt=0, allow_inf_nan=False)
    pixel_size_mm: float = Field(gt=0, allow_inf_nan=False)
    working_distance_mm: float = Field(gt=0, allow_inf_nan=False)
    principal_point_px: list[float] = Field(min_length=2, max_length=2)
    distortion_coefficients: list[float] = Field(default_factory=list, max_length=14)
    image_width_px: int = Field(gt=0)
    image_height_px: int = Field(gt=0)

    @field_validator("principal_point_px", "distortion_coefficients")
    @classmethod
    def _finite_values(cls, values: list[float]) -> list[float]:
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Calibration geometry values must be finite.")
        return values


class CalibrationUncertainty(BaseModel):
    """Bounded calibration uncertainty budget."""

    model_config = ConfigDict(extra="forbid")

    scale_factor: float = Field(ge=0, le=1, allow_inf_nan=False)
    translation_mm: float = Field(ge=0, allow_inf_nan=False)
    angular_deg: float = Field(ge=0, allow_inf_nan=False)
    coverage_probability: float = Field(gt=0, le=1, allow_inf_nan=False)


class CalibrationSnapshot(BaseModel):
    """Immutable calibration content delivered to an execution stage."""

    model_config = ConfigDict(extra="forbid")

    calibration_version_id: str = Field(min_length=1, max_length=36)
    version: str = Field(min_length=1, max_length=128)
    station_id: str = Field(min_length=1, max_length=36)
    camera_id: str | None = Field(default=None, min_length=1, max_length=36)
    lens_id: str | None = Field(default=None, min_length=1, max_length=128)
    geometry: CalibrationGeometry
    uncertainty: CalibrationUncertainty
    status: str = Field(min_length=1, max_length=32)
    checksum: str = Field(min_length=64, max_length=64)
    notes: str | None = Field(default=None, max_length=2000)

    def content(self) -> dict[str, Any]:
        """Return exactly the content covered by the registry checksum."""

        return {
            "version": self.version,
            "station_id": self.station_id,
            "camera_id": self.camera_id,
            "lens_id": self.lens_id,
            "geometry": self.geometry.model_dump(mode="json"),
            "uncertainty": self.uncertainty.model_dump(mode="json"),
            "notes": self.notes,
        }

    def validate(
        self,
        *,
        station_id: str | None = None,
        camera_id: str | None = None,
        lens_id: str | None = None,
        match_scope: bool = False,
    ) -> None:
        """Reject unapproved, tampered, or differently scoped calibration."""

        if self.status != "approved":
            raise CalibrationError("Calibration version is not approved.")
        if match_scope and (
            self.station_id != station_id or self.camera_id != camera_id or self.lens_id != lens_id
        ):
            raise CalibrationError("Calibration station/camera/lens scope does not match.")
        expected = calibration_checksum(self.content())
        if not hmac.compare_digest(expected, self.checksum):
            raise CalibrationError("Calibration checksum does not match its content.")


def calibration_checksum(payload: dict[str, Any]) -> str:
    """Compute the same canonical SHA-256 digest as the backend registry."""

    content = {key: value for key, value in payload.items() if key != "checksum"}
    serialized = json.dumps(
        content,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


__all__ = [
    "CalibrationGeometry",
    "CalibrationSnapshot",
    "CalibrationUncertainty",
    "calibration_checksum",
]
