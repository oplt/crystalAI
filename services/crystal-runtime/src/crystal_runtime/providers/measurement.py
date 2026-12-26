"""Real calibrated planar point/edge measurements using OpenCV geometry."""

import math
from typing import Literal

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from crystal_runtime.calibration import CalibrationSnapshot
from crystal_runtime.exceptions import CalibrationError, MeasurementError


class PixelROI(BaseModel):
    """Axis-aligned original-image ROI in xyxy pixel coordinates."""

    model_config = ConfigDict(extra="forbid")

    x1: float
    y1: float
    x2: float
    y2: float

    @model_validator(mode="before")
    @classmethod
    def _from_list(cls, value):
        if isinstance(value, (list, tuple)) and len(value) == 4:
            return {"x1": value[0], "y1": value[1], "x2": value[2], "y2": value[3]}
        return value

    @model_validator(mode="after")
    def _valid(self) -> "PixelROI":
        values = [self.x1, self.y1, self.x2, self.y2]
        if not all(math.isfinite(value) for value in values):
            raise ValueError("ROI coordinates must be finite.")
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError("ROI must have positive width and height.")
        return self

    def as_list(self) -> list[float]:
        return [self.x1, self.y1, self.x2, self.y2]


class MeasurementRequest(BaseModel):
    """Explicit points, ROI, scope, and lineage for one measurement."""

    model_config = ConfigDict(extra="forbid")

    calibration_version_id: str = Field(min_length=1, max_length=36)
    calibration_checksum: str = Field(min_length=64, max_length=64)
    station_id: str = Field(min_length=1, max_length=36)
    camera_id: str = Field(min_length=1, max_length=36)
    lens_id: str = Field(min_length=1, max_length=128)
    points: list[list[float]] = Field(min_length=2, max_length=2)
    roi: PixelROI
    unit: Literal["mm", "cm", "m"] = "mm"
    method: Literal["point_distance", "edge_length"] = "edge_length"

    @model_validator(mode="after")
    def _valid_points(self) -> "MeasurementRequest":
        if any(
            len(point) != 2 or not all(math.isfinite(v) for v in point) for point in self.points
        ):
            raise ValueError("Each measurement point must contain two finite coordinates.")
        return self


class MeasurementResult(BaseModel):
    """Physical measurement with uncertainty and immutable calibration lineage."""

    model_config = ConfigDict(extra="forbid")

    method: Literal["point_distance", "edge_length"]
    value: float = Field(ge=0, allow_inf_nan=False)
    unit: Literal["mm", "cm", "m"]
    uncertainty: float = Field(ge=0, allow_inf_nan=False)
    coverage_probability: float = Field(gt=0, le=1)
    points_px: list[list[float]]
    roi: list[float]
    calibration_version_id: str
    calibration_version: str
    calibration_checksum: str
    station_id: str
    camera_id: str | None = None
    lens_id: str | None = None


class DimensionalMeasurementProvider:
    """Measure two points on a calibrated froparallel planar ROI."""

    name = "measurement"

    def load(self, _model_path: str | None = None) -> None:
        """Measurement has no model artifact; calibration is supplied per request."""

    def close(self) -> None:
        """No runtime resources are held by this provider."""

    def predict(
        self,
        image: np.ndarray,
        request: MeasurementRequest | None = None,
        calibration: CalibrationSnapshot | None = None,
    ) -> MeasurementResult:
        if request is None or calibration is None:
            raise MeasurementError(
                "Measurement requires an explicit request and approved calibration snapshot."
            )
        return self.measure(image, request=request, calibration=calibration)

    def measure(
        self,
        image: np.ndarray,
        *,
        request: MeasurementRequest,
        calibration: CalibrationSnapshot,
    ) -> MeasurementResult:
        try:
            calibration.validate(
                station_id=request.station_id,
                camera_id=request.camera_id,
                lens_id=request.lens_id,
                match_scope=True,
            )
        except CalibrationError:
            raise
        except (AttributeError, TypeError, ValueError) as exc:
            raise CalibrationError("Calibration snapshot is malformed.") from exc
        if (
            request.calibration_version_id != calibration.calibration_version_id
            or request.calibration_checksum != calibration.checksum
        ):
            raise CalibrationError("Measurement calibration lineage does not match the snapshot.")

        array = np.asarray(image)
        if array.size == 0 or array.ndim not in {2, 3}:
            raise MeasurementError("Measurement requires a non-empty image.")
        if array.ndim == 3 and array.shape[2] not in {1, 3, 4}:
            raise MeasurementError("Measurement image has an unsupported channel count.")
        if not np.issubdtype(array.dtype, np.number) or not np.isfinite(array).all():
            raise MeasurementError("Measurement image must contain finite numeric pixels.")
        height, width = array.shape[:2]
        geometry = calibration.geometry
        if (width, height) != (geometry.image_width_px, geometry.image_height_px):
            raise MeasurementError("Image dimensions do not match the calibration geometry.")

        roi = request.roi
        if roi.x1 < 0 or roi.y1 < 0 or roi.x2 > width or roi.y2 > height:
            raise MeasurementError("Measurement ROI is outside the image.")
        for x, y in request.points:
            if not (roi.x1 <= x <= roi.x2 and roi.y1 <= y <= roi.y2):
                raise MeasurementError("Measurement points must lie inside the ROI.")
        if request.points[0] == request.points[1]:
            raise MeasurementError("Measurement points must be distinct.")

        focal_px = geometry.focal_length_mm / geometry.pixel_size_mm
        camera_matrix = np.array(
            [
                [focal_px, 0.0, geometry.principal_point_px[0]],
                [0.0, focal_px, geometry.principal_point_px[1]],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )
        distortion = np.asarray(geometry.distortion_coefficients, dtype=np.float64)
        if distortion.size == 0:
            distortion = np.zeros(5, dtype=np.float64)
        points = np.asarray(request.points, dtype=np.float64).reshape(-1, 1, 2)
        try:
            normalized = cv2.undistortPoints(points, camera_matrix, distortion).reshape(-1, 2)
        except cv2.error as exc:
            raise MeasurementError(f"Could not undistort measurement points: {exc}") from exc
        if not np.isfinite(normalized).all():
            raise MeasurementError("Undistorted measurement points are not finite.")
        separation = normalized[1] - normalized[0]
        distance_mm = float(geometry.working_distance_mm * np.linalg.norm(separation))
        if not math.isfinite(distance_mm) or distance_mm <= 0:
            raise MeasurementError("Calibrated measurement distance must be positive and finite.")

        uncertainty = calibration.uncertainty
        angular_radians = math.radians(uncertainty.angular_deg)
        if abs(angular_radians) >= math.pi / 2:
            raise MeasurementError("Angular uncertainty must be less than 90 degrees.")
        uncertainty_mm = math.sqrt(
            (distance_mm * uncertainty.scale_factor) ** 2
            + uncertainty.translation_mm**2
            + (distance_mm * math.tan(angular_radians)) ** 2
        )
        mm_per_unit = {"mm": 1.0, "cm": 10.0, "m": 1000.0}[request.unit]
        return MeasurementResult(
            method=request.method,
            value=distance_mm / mm_per_unit,
            unit=request.unit,
            uncertainty=uncertainty_mm / mm_per_unit,
            coverage_probability=uncertainty.coverage_probability,
            points_px=[[float(x), float(y)] for x, y in request.points],
            roi=roi.as_list(),
            calibration_version_id=calibration.calibration_version_id,
            calibration_version=calibration.version,
            calibration_checksum=calibration.checksum,
            station_id=calibration.station_id,
            camera_id=calibration.camera_id,
            lens_id=calibration.lens_id,
        )


__all__ = [
    "DimensionalMeasurementProvider",
    "MeasurementRequest",
    "MeasurementResult",
    "PixelROI",
]
