"""6D pose estimation and evaluation for one explicitly defined simulation model."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Literal

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from crystal_robotics.contracts import (
    RigidTransform,
    SimulationRgbdFrame,
    quaternion_xyzw_from_rotation,
)

BENCHMARK_ID = "crystal_asymmetric_pyramid_v1"
OBJECT_MODEL_ID = "crystal_asymmetric_pyramid_v1"
POSE_BENCHMARKS: dict[str, np.ndarray] = {
    BENCHMARK_ID: np.array(
        [
            [0.000, 0.000, 0.000],
            [0.080, 0.000, 0.000],
            [0.000, 0.050, 0.000],
            [0.010, 0.015, 0.060],
            [0.070, 0.035, 0.018],
            [0.018, 0.045, 0.032],
        ],
        dtype=np.float64,
    )
}


class ModelKeypoint(BaseModel):
    """2D image point paired with a fixed benchmark-model landmark index."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0, le=5)
    u_px: float = Field(allow_inf_nan=False)
    v_px: float = Field(allow_inf_nan=False)


class PoseEstimate(BaseModel):
    """World pose for the benchmark object and camera-frame 6x6 tangent covariance."""

    model_config = ConfigDict(extra="forbid")

    frame_id: str
    benchmark_id: Literal["crystal_asymmetric_pyramid_v1"]
    object_model_id: Literal["crystal_asymmetric_pyramid_v1"]
    observed_at: datetime
    camera_T_object: RigidTransform
    world_T_object: RigidTransform
    quaternion_xyzw: tuple[float, float, float, float]
    quaternion_order: Literal["xyzw"] = "xyzw"
    pose_covariance_camera: list[list[float]]
    covariance_order: Literal["rotation_xyz_rad_then_translation_xyz_m"] = (
        "rotation_xyz_rad_then_translation_xyz_m"
    )
    reprojection_rmse_px: float = Field(ge=0, allow_inf_nan=False)
    calibration_id: str
    calibration_checksum: str
    calibration_snapshot_checksum: str

    @model_validator(mode="after")
    def validate_pose_contract(self) -> PoseEstimate:
        if self.world_T_object.parent_frame != "world":
            raise ValueError("Pose transform must be world_T_object.")
        if self.world_T_object.translation_unit != "m":
            raise ValueError("Pose translation must use meters.")
        covariance = np.asarray(self.pose_covariance_camera, dtype=np.float64)
        if covariance.shape != (6, 6) or not np.isfinite(covariance).all():
            raise ValueError("Pose covariance must be a finite 6x6 matrix.")
        if not np.allclose(covariance, covariance.T, atol=1e-8):
            raise ValueError("Pose covariance must be symmetric.")
        if np.linalg.eigvalsh(covariance).min() < -1e-8:
            raise ValueError("Pose covariance must be positive semidefinite.")
        quaternion = np.asarray(self.quaternion_xyzw)
        if not math.isclose(float(np.linalg.norm(quaternion)), 1.0, abs_tol=1e-6):
            raise ValueError("Pose quaternion must be normalized in xyzw order.")
        return self


class PoseTruth(BaseModel):
    """Known simulation ground truth, only used for benchmark evaluation."""

    model_config = ConfigDict(extra="forbid")

    world_T_object: RigidTransform

    @model_validator(mode="after")
    def validate_truth_frames(self) -> PoseTruth:
        if (
            self.world_T_object.parent_frame != "world"
            or self.world_T_object.child_frame != "object"
        ):
            raise ValueError("Simulation truth must be world_T_object.")
        return self


class PoseError(BaseModel):
    """Pose benchmark errors against simulation ground truth."""

    translation_error_m: float = Field(ge=0, allow_inf_nan=False)
    rotation_error_deg: float = Field(ge=0, le=180, allow_inf_nan=False)
    reprojection_rmse_px: float = Field(ge=0, allow_inf_nan=False)


def estimate_benchmark_pose(
    frame: SimulationRgbdFrame,
    *,
    benchmark_id: str,
    keypoints: list[ModelKeypoint],
    object_frame: str = "object",
    now: datetime | None = None,
    max_age_seconds: float = 2.0,
) -> PoseEstimate:
    """Estimate 6D pose only from model-specific 2D/3D correspondences, never a box."""

    frame.calibration.verify_snapshot()
    frame.validate_freshness(now=now, max_age_seconds=max_age_seconds)
    if benchmark_id not in POSE_BENCHMARKS:
        raise ValueError(f"Unsupported pose benchmark: {benchmark_id}")
    if len(keypoints) != len(POSE_BENCHMARKS[benchmark_id]):
        raise ValueError("Pose benchmark requires every defined model keypoint.")
    indices = [keypoint.index for keypoint in keypoints]
    if set(indices) != set(range(len(POSE_BENCHMARKS[benchmark_id]))):
        raise ValueError("Pose keypoints must uniquely cover the defined object model.")
    intrinsics = frame.calibration.intrinsics
    if any(
        point.u_px < 0
        or point.u_px >= intrinsics.image_width_px
        or point.v_px < 0
        or point.v_px >= intrinsics.image_height_px
        for point in keypoints
    ):
        raise ValueError("Pose keypoints must lie inside the calibrated image.")

    model_points = POSE_BENCHMARKS[benchmark_id][indices]
    image_points = np.asarray([[item.u_px, item.v_px] for item in keypoints], dtype=np.float64)
    if (
        len(np.unique(image_points, axis=0)) != len(image_points)
        or np.linalg.matrix_rank(image_points - image_points.mean(axis=0)) < 2
    ):
        raise ValueError("Pose keypoints are geometrically degenerate or ambiguous.")
    camera_matrix = np.array(
        [
            [intrinsics.fx_px, 0.0, intrinsics.cx_px],
            [0.0, intrinsics.fy_px, intrinsics.cy_px],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    distortion = np.asarray(intrinsics.distortion_coefficients, dtype=np.float64)
    if distortion.size == 0:
        distortion = np.zeros(5, dtype=np.float64)
    success, rotation_vector, translation_vector = cv2.solvePnP(
        model_points,
        image_points,
        camera_matrix,
        distortion,
        flags=cv2.SOLVEPNP_ITERATIVE,
    )
    if not success:
        raise ValueError("PnP failed to estimate the defined object model pose.")
    rotation_vector, translation_vector = cv2.solvePnPRefineLM(
        model_points,
        image_points,
        camera_matrix,
        distortion,
        rotation_vector,
        translation_vector,
    )
    if not np.isfinite(rotation_vector).all() or not np.isfinite(translation_vector).all():
        raise ValueError("PnP returned a nonfinite pose.")
    rotation_camera_object, _ = cv2.Rodrigues(rotation_vector)
    if np.any((model_points @ rotation_camera_object.T + translation_vector.reshape(3))[:, 2] <= 0):
        raise ValueError("Pose places object landmarks behind the camera.")
    camera_T_object = np.eye(4, dtype=np.float64)
    camera_T_object[:3, :3] = rotation_camera_object
    camera_T_object[:3, 3] = translation_vector.reshape(3)
    camera_T_object_transform = RigidTransform(
        parent_frame="camera_optical",
        child_frame=object_frame,
        matrix=camera_T_object.tolist(),
    )
    world_T_camera = np.asarray(frame.calibration.world_T_camera.matrix, dtype=np.float64)
    world_T_object_matrix = world_T_camera @ camera_T_object
    world_T_object = RigidTransform(
        parent_frame="world",
        child_frame=object_frame,
        matrix=world_T_object_matrix.tolist(),
    )

    projected, jacobian = cv2.projectPoints(
        model_points,
        rotation_vector,
        translation_vector,
        camera_matrix,
        distortion,
    )
    residual = projected.reshape(-1, 2) - image_points
    reprojection_rmse = float(np.sqrt(np.mean(np.sum(residual**2, axis=1))))
    pose_jacobian = jacobian[:, :6]
    information = pose_jacobian.T @ pose_jacobian
    if np.linalg.matrix_rank(pose_jacobian) != 6:
        raise ValueError("Pose orientation/translation is not observable from these keypoints.")
    covariance = frame.calibration.pixel_sigma_px**2 * np.linalg.pinv(information)
    covariance = (covariance + covariance.T) / 2.0
    quaternion = quaternion_xyzw_from_rotation(world_T_object_matrix[:3, :3])

    return PoseEstimate(
        frame_id=frame.frame_id,
        benchmark_id=benchmark_id,
        object_model_id=OBJECT_MODEL_ID,
        observed_at=frame.observed_at,
        camera_T_object=camera_T_object_transform,
        world_T_object=world_T_object,
        quaternion_xyzw=quaternion,
        pose_covariance_camera=covariance.tolist(),
        reprojection_rmse_px=reprojection_rmse,
        calibration_id=frame.calibration.provenance.calibration_id,
        calibration_checksum=frame.calibration.provenance.calibration_checksum,
        calibration_snapshot_checksum=frame.calibration.provenance.snapshot_checksum,
    )


def evaluate_pose(estimate: PoseEstimate, truth: PoseTruth) -> PoseError:
    """Compute translation and geodesic rotation error against known simulation truth."""

    estimate_matrix = np.asarray(estimate.world_T_object.matrix, dtype=np.float64)
    truth_matrix = np.asarray(truth.world_T_object.matrix, dtype=np.float64)
    if estimate.world_T_object.child_frame != truth.world_T_object.child_frame:
        raise ValueError("Estimated pose and truth must use the same object frame.")
    translation_error = float(np.linalg.norm(estimate_matrix[:3, 3] - truth_matrix[:3, 3]))
    relative_rotation = estimate_matrix[:3, :3].T @ truth_matrix[:3, :3]
    cosine = float(np.clip((np.trace(relative_rotation) - 1.0) / 2.0, -1.0, 1.0))
    rotation_error = math.degrees(math.acos(cosine))
    return PoseError(
        translation_error_m=translation_error,
        rotation_error_deg=rotation_error,
        reprojection_rmse_px=estimate.reprojection_rmse_px,
    )


__all__ = [
    "BENCHMARK_ID",
    "OBJECT_MODEL_ID",
    "ModelKeypoint",
    "PoseError",
    "PoseEstimate",
    "PoseTruth",
    "estimate_benchmark_pose",
    "evaluate_pose",
]
