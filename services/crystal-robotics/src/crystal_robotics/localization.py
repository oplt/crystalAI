"""RGB-D object-center localization; detection boxes do not estimate orientation."""

from __future__ import annotations

import hashlib
import math
from datetime import datetime
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from crystal_robotics.contracts import SimulationRgbdFrame, apply_transform


class BoundingBoxPx(BaseModel):
    """Axis-aligned detector box in the original RGB image pixel coordinates."""

    model_config = ConfigDict(extra="forbid")

    x1: float = Field(allow_inf_nan=False)
    y1: float = Field(allow_inf_nan=False)
    x2: float = Field(allow_inf_nan=False)
    y2: float = Field(allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_box(self) -> BoundingBoxPx:
        if self.x1 < 0 or self.y1 < 0 or self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError("Bounding box must be finite, positive-area, and inside the image.")
        return self


class LocalizationEstimate(BaseModel):
    """Camera/world point estimate and its 3x3 covariance in square meters."""

    model_config = ConfigDict(extra="forbid")

    frame_id: str
    orientation_status: Literal["unavailable_from_box"] = "unavailable_from_box"
    quaternion_xyzw: None = None
    object_label: str = Field(min_length=1, max_length=128)
    observed_at: datetime
    world_frame: str
    camera_frame: str
    transform_direction: str = "world_T_camera"
    translation_unit: str = "m"
    point_camera_m: tuple[float, float, float]
    point_world_m: tuple[float, float, float]
    covariance_world_m2: list[list[float]]
    depth_sample_m: float = Field(gt=0, allow_inf_nan=False)
    valid_depth_fraction: float = Field(ge=0.5, le=1.0)
    calibration_id: str
    calibration_checksum: str
    calibration_snapshot_checksum: str
    rgb_sha256: str
    depth_sha256: str

    @model_validator(mode="after")
    def validate_covariance(self) -> LocalizationEstimate:
        covariance = np.asarray(self.covariance_world_m2, dtype=np.float64)
        if covariance.shape != (3, 3) or not np.isfinite(covariance).all():
            raise ValueError("Localization covariance must be a finite 3x3 matrix.")
        if not np.allclose(covariance, covariance.T, atol=1e-10):
            raise ValueError("Localization covariance must be symmetric.")
        if np.linalg.eigvalsh(covariance).min() < -1e-10:
            raise ValueError("Localization covariance must be positive semidefinite.")
        if self.transform_direction != "world_T_camera" or self.translation_unit != "m":
            raise ValueError("Localization output requires world_T_camera and meter units.")
        return self


def _image_digest(image: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(image).tobytes()).hexdigest()


def localize_object(
    frame: SimulationRgbdFrame,
    *,
    object_label: str,
    bbox: BoundingBoxPx,
    now: datetime | None = None,
    max_age_seconds: float = 2.0,
    minimum_valid_depth_fraction: float = 0.5,
) -> LocalizationEstimate:
    """Lift a 2D detection center into world coordinates using calibrated RGB-D."""

    if (
        not math.isfinite(minimum_valid_depth_fraction)
        or not 0.5 <= minimum_valid_depth_fraction <= 1
    ):
        raise ValueError("Minimum valid depth fraction must be between 0.5 and 1.")
    frame.calibration.verify_snapshot()
    frame.validate_freshness(now=now, max_age_seconds=max_age_seconds)
    intrinsics = frame.calibration.intrinsics
    if any(value != 0 for value in intrinsics.distortion_coefficients):
        raise ValueError("Box localization requires rectified, aligned RGB-D images.")
    width, height = intrinsics.image_width_px, intrinsics.image_height_px
    if bbox.x2 > width or bbox.y2 > height:
        raise ValueError("Bounding box exceeds calibrated image dimensions.")
    center_x = (bbox.x1 + bbox.x2) / 2.0
    center_y = (bbox.y1 + bbox.y2) / 2.0
    margin_x = max(0, int((bbox.x2 - bbox.x1) * 0.25))
    margin_y = max(0, int((bbox.y2 - bbox.y1) * 0.25))
    x1 = max(0, math.floor(bbox.x1) + margin_x)
    y1 = max(0, math.floor(bbox.y1) + margin_y)
    x2 = min(width, math.ceil(bbox.x2) - margin_x)
    y2 = min(height, math.ceil(bbox.y2) - margin_y)
    samples = np.asarray(frame.depth_m[y1:y2, x1:x2], dtype=np.float64)
    if samples.size == 0:
        raise ValueError("Detection box contains no depth pixels.")
    valid = samples[np.isfinite(samples) & (samples > 0)]
    valid_fraction = float(valid.size / samples.size)
    if valid_fraction < minimum_valid_depth_fraction:
        raise ValueError("Detection box is missing sufficient valid depth.")
    depth_m = float(np.median(valid))
    if not math.isfinite(depth_m):
        raise ValueError("Depth sample is not finite.")

    point_camera = np.array(
        [
            (center_x - intrinsics.cx_px) * depth_m / intrinsics.fx_px,
            (center_y - intrinsics.cy_px) * depth_m / intrinsics.fy_px,
            depth_m,
        ],
        dtype=np.float64,
    )
    point_world = apply_transform(frame.calibration.world_T_camera, point_camera)

    jacobian = np.array(
        [
            [
                depth_m / intrinsics.fx_px,
                0.0,
                (center_x - intrinsics.cx_px) / intrinsics.fx_px,
            ],
            [
                0.0,
                depth_m / intrinsics.fy_px,
                (center_y - intrinsics.cy_px) / intrinsics.fy_px,
            ],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    pixel_variance = frame.calibration.pixel_sigma_px**2
    robust_depth_sigma = 1.4826 * float(np.median(np.abs(valid - depth_m)))
    depth_variance = max(frame.calibration.depth_sigma_m, robust_depth_sigma) ** 2
    input_covariance = np.diag([pixel_variance, pixel_variance, depth_variance])
    covariance_camera = jacobian @ input_covariance @ jacobian.T
    rotation = np.asarray(frame.calibration.world_T_camera.matrix, dtype=np.float64)[:3, :3]
    covariance_world = rotation @ covariance_camera @ rotation.T

    transform = frame.calibration.world_T_camera
    return LocalizationEstimate(
        frame_id=frame.frame_id,
        object_label=object_label,
        observed_at=frame.observed_at,
        world_frame=transform.parent_frame,
        camera_frame=transform.child_frame,
        point_camera_m=tuple(float(value) for value in point_camera),
        point_world_m=tuple(float(value) for value in point_world),
        covariance_world_m2=covariance_world.tolist(),
        depth_sample_m=depth_m,
        valid_depth_fraction=valid_fraction,
        calibration_id=frame.calibration.provenance.calibration_id,
        calibration_checksum=frame.calibration.provenance.calibration_checksum,
        calibration_snapshot_checksum=frame.calibration.provenance.snapshot_checksum,
        rgb_sha256=_image_digest(frame.rgb8),
        depth_sha256=_image_digest(frame.depth_m),
    )


__all__ = ["BoundingBoxPx", "LocalizationEstimate", "localize_object"]
