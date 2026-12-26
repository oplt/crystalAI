"""Validated RGB-D, calibration, and rigid-transform contracts.

Coordinates use right-handed ROS REP-103 frames. Camera frames use the ROS
optical convention (x right, y down, z forward). A transform named
``parent_T_child`` maps a point expressed in ``child`` into ``parent``.
All translations and depth values are meters; image coordinates are pixels.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, datetime
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Matrix3 = list[list[float]]
Matrix4 = list[list[float]]
Finite = Annotated[float, Field(allow_inf_nan=False)]


class CameraIntrinsics(BaseModel):
    """Calibrated pinhole intrinsics for one exact RGB-D image size."""

    model_config = ConfigDict(extra="forbid")

    fx_px: Finite = Field(gt=0)
    fy_px: Finite = Field(gt=0)
    cx_px: Finite
    cy_px: Finite
    image_width_px: int = Field(gt=0)
    image_height_px: int = Field(gt=0)
    distortion_coefficients: list[Finite] = Field(default_factory=list, max_length=14)


class RigidTransform(BaseModel):
    """Rigid ``parent_T_child`` transform with meter translations."""

    model_config = ConfigDict(extra="forbid")

    parent_frame: str = Field(min_length=1, max_length=128)
    child_frame: str = Field(min_length=1, max_length=128)
    translation_unit: Literal["m"] = "m"
    matrix: Matrix4

    @model_validator(mode="after")
    def validate_se3(self) -> RigidTransform:
        matrix = np.asarray(self.matrix, dtype=np.float64)
        if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
            raise ValueError("Transform must be a finite 4x4 matrix.")
        if not np.allclose(matrix[3], [0.0, 0.0, 0.0, 1.0], atol=1e-8):
            raise ValueError("Transform must have homogeneous bottom row [0, 0, 0, 1].")
        rotation = matrix[:3, :3]
        if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6):
            raise ValueError("Transform rotation must be orthonormal.")
        determinant = float(np.linalg.det(rotation))
        if not math.isclose(determinant, 1.0, abs_tol=1e-6):
            raise ValueError("Transform rotation must be right-handed with determinant +1.")
        if self.parent_frame == self.child_frame:
            raise ValueError("Transform parent and child frames must differ.")
        return self


class CalibrationProvenance(BaseModel):
    """Approved source calibration and checksum for a robotics snapshot."""

    model_config = ConfigDict(extra="forbid")

    calibration_id: str = Field(min_length=1, max_length=36)
    calibration_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["approved"]
    station_id: str = Field(min_length=1, max_length=36)
    camera_id: str = Field(min_length=1, max_length=36)
    approved_at: datetime

    @field_validator("approved_at")
    @classmethod
    def require_aware_approval_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Calibration approval timestamp must include a timezone.")
        return value.astimezone(UTC)


class RoboticsCalibration(BaseModel):
    """Immutable calibrated camera-to-world transform and uncertainty budget."""

    model_config = ConfigDict(extra="forbid")

    intrinsics: CameraIntrinsics
    world_T_camera: RigidTransform
    provenance: CalibrationProvenance
    pixel_sigma_px: Finite = Field(gt=0, le=10)
    depth_sigma_m: Finite = Field(gt=0, le=1)

    @model_validator(mode="after")
    def validate_scope_and_digest(self) -> RoboticsCalibration:
        if self.world_T_camera.parent_frame != "world":
            raise ValueError("Camera extrinsic must be named world_T_camera.")
        if self.world_T_camera.child_frame != "camera_optical":
            raise ValueError("Camera extrinsic child frame must be camera_optical.")
        self.verify_snapshot()
        return self

    def verify_snapshot(self) -> None:
        expected = robotics_calibration_checksum(
            intrinsics=self.intrinsics,
            world_T_camera=self.world_T_camera,
            pixel_sigma_px=self.pixel_sigma_px,
            depth_sigma_m=self.depth_sigma_m,
            provenance=self.provenance,
        )
        if expected != self.provenance.snapshot_checksum:
            raise ValueError("Robotics calibration snapshot checksum does not match its content.")


def robotics_calibration_checksum(
    *,
    intrinsics: CameraIntrinsics,
    world_T_camera: RigidTransform,
    pixel_sigma_px: float,
    depth_sigma_m: float,
    provenance: CalibrationProvenance,
) -> str:
    """Hash all intrinsics, extrinsics, units, and uncertainty in a stable order."""
    content = {
        "intrinsics": intrinsics.model_dump(mode="json"),
        "world_T_camera": world_T_camera.model_dump(mode="json"),
        "pixel_sigma_px": pixel_sigma_px,
        "depth_sigma_m": depth_sigma_m,
        "calibration_id": provenance.calibration_id,
        "calibration_checksum": provenance.calibration_checksum,
        "station_id": provenance.station_id,
        "camera_id": provenance.camera_id,
    }
    encoded = json.dumps(
        content, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


class SimulationRgbdFrame(BaseModel):
    """Simulation frame with RGB8 pixels and depth already normalized to meters."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    frame_id: str = Field(min_length=1, max_length=128)
    observed_at: datetime
    rgb8: np.ndarray
    depth_m: np.ndarray
    depth_encoding: Literal["32FC1_m", "16UC1_mm"]
    calibration: RoboticsCalibration

    @field_validator("observed_at")
    @classmethod
    def require_aware_observation_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Observation timestamp must include a timezone.")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_images(self) -> SimulationRgbdFrame:
        self.calibration.verify_snapshot()
        width = self.calibration.intrinsics.image_width_px
        height = self.calibration.intrinsics.image_height_px
        if self.rgb8.shape != (height, width, 3) or self.rgb8.dtype != np.uint8:
            raise ValueError("RGB input must be uint8 RGB8 with calibrated image dimensions.")
        if self.depth_m.shape != (height, width) or not np.issubdtype(
            self.depth_m.dtype, np.number
        ):
            raise ValueError("Depth input must match calibrated image dimensions.")
        if self.depth_encoding == "16UC1_mm" and not np.issubdtype(self.depth_m.dtype, np.floating):
            raise ValueError("16UC1_mm depth must be converted to meters before frame creation.")
        if not self.calibration.provenance.approved_at <= self.observed_at:
            raise ValueError("Observation predates the calibration approval.")
        return self

    def validate_freshness(
        self,
        *,
        now: datetime | None = None,
        max_age_seconds: float = 2.0,
        future_tolerance_seconds: float = 0.1,
    ) -> None:
        reference = now.astimezone(UTC) if now is not None else datetime.now(UTC)
        age = (reference - self.observed_at).total_seconds()
        if age < -future_tolerance_seconds:
            raise ValueError("Observation timestamp is in the future.")
        if age > max_age_seconds:
            raise ValueError("Observation is stale.")


def decode_depth_buffer(depth: np.ndarray, *, encoding: str) -> np.ndarray:
    """Normalize only explicitly specified ROS depth encodings to float32 meters."""

    if encoding == "32FC1":
        if not np.issubdtype(depth.dtype, np.floating):
            raise ValueError("32FC1 depth buffer must use a floating-point dtype.")
        result = depth.astype(np.float32, copy=False)
    elif encoding == "16UC1":
        if depth.dtype.kind != "u" or depth.dtype.itemsize != 2:
            raise ValueError("16UC1 depth buffer must use uint16 millimeter values.")
        result = depth.astype(np.float32) / 1000.0
    else:
        raise ValueError(f"Unsupported depth encoding: {encoding}")
    return result


def apply_transform(transform: RigidTransform, point_child_m: np.ndarray) -> np.ndarray:
    """Apply ``parent_T_child`` to a 3D point expressed in the child frame."""

    point = np.asarray(point_child_m, dtype=np.float64)
    if point.shape != (3,) or not np.isfinite(point).all():
        raise ValueError("Transform input must be a finite 3D point.")
    matrix = np.asarray(transform.matrix, dtype=np.float64)
    return (matrix[:3, :3] @ point) + matrix[:3, 3]


def quaternion_xyzw_from_rotation(rotation: np.ndarray) -> tuple[float, float, float, float]:
    """Convert a right-handed 3x3 rotation matrix to normalized ROS xyzw ordering."""

    matrix = np.asarray(rotation, dtype=np.float64)
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
        raise ValueError("Rotation must be a finite 3x3 matrix.")
    trace = float(np.trace(matrix))
    if trace > 0:
        scale = math.sqrt(trace + 1.0) * 2.0
        quaternion = (
            (matrix[2, 1] - matrix[1, 2]) / scale,
            (matrix[0, 2] - matrix[2, 0]) / scale,
            (matrix[1, 0] - matrix[0, 1]) / scale,
            0.25 * scale,
        )
    else:
        axis = int(np.argmax(np.diag(matrix)))
        if axis == 0:
            scale = math.sqrt(1.0 + matrix[0, 0] - matrix[1, 1] - matrix[2, 2]) * 2.0
            quaternion = (
                0.25 * scale,
                (matrix[0, 1] + matrix[1, 0]) / scale,
                (matrix[0, 2] + matrix[2, 0]) / scale,
                (matrix[2, 1] - matrix[1, 2]) / scale,
            )
        elif axis == 1:
            scale = math.sqrt(1.0 + matrix[1, 1] - matrix[0, 0] - matrix[2, 2]) * 2.0
            quaternion = (
                (matrix[0, 1] + matrix[1, 0]) / scale,
                0.25 * scale,
                (matrix[1, 2] + matrix[2, 1]) / scale,
                (matrix[0, 2] - matrix[2, 0]) / scale,
            )
        else:
            scale = math.sqrt(1.0 + matrix[2, 2] - matrix[0, 0] - matrix[1, 1]) * 2.0
            quaternion = (
                (matrix[0, 2] + matrix[2, 0]) / scale,
                (matrix[1, 2] + matrix[2, 1]) / scale,
                0.25 * scale,
                (matrix[1, 0] - matrix[0, 1]) / scale,
            )
    norm = math.sqrt(sum(value * value for value in quaternion))
    if not math.isfinite(norm) or norm <= 0:
        raise ValueError("Rotation produced an invalid quaternion.")
    return tuple(value / norm for value in quaternion)
