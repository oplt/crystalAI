"""Isolated simulation-first robotics perception package."""

from crystal_robotics.contracts import (
    CalibrationProvenance,
    CameraIntrinsics,
    RigidTransform,
    RoboticsCalibration,
    SimulationRgbdFrame,
)
from crystal_robotics.localization import BoundingBoxPx, LocalizationEstimate, localize_object

__all__ = [
    "BoundingBoxPx",
    "CameraIntrinsics",
    "CalibrationProvenance",
    "LocalizationEstimate",
    "RoboticsCalibration",
    "RigidTransform",
    "SimulationRgbdFrame",
    "localize_object",
]
