"""Public contracts for simulation-only robotics calibration and jobs."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
Matrix3 = list[list[FiniteFloat]]
Matrix4 = list[list[FiniteFloat]]
PoseCovariance = list[list[FiniteFloat]]
POSE_BENCHMARK_ID = "crystal_asymmetric_pyramid_v1"
PICK_SCENE_ID = "panda_table_pick_v1"
PICK_STACK_VERSION = "ros_jazzy_gazebo_harmonic_moveit2"
RIGID_MATRIX_DIMENSION = 4
POSE_KEYPOINT_COUNT = 6


def _validate_rigid_matrix(matrix: Matrix4) -> None:
    if len(matrix) != RIGID_MATRIX_DIMENSION or any(
        len(row) != RIGID_MATRIX_DIMENSION for row in matrix
    ):
        raise ValueError("Transform must be a 4x4 homogeneous matrix.")
    if any(not math.isfinite(value) for row in matrix for value in row):
        raise ValueError("Transform values must be finite.")
    if any(
        not math.isclose(actual, expected, abs_tol=1e-8)
        for actual, expected in zip(matrix[3], (0.0, 0.0, 0.0, 1.0), strict=True)
    ):
        raise ValueError("Transform bottom row must be [0, 0, 0, 1].")
    rotation = [row[:3] for row in matrix[:3]]
    for first in range(3):
        for second in range(3):
            dot = sum(rotation[row][first] * rotation[row][second] for row in range(3))
            if not math.isclose(dot, float(first == second), abs_tol=1e-6):
                raise ValueError("Transform rotation must be orthonormal.")
    determinant = (
        rotation[0][0] * (rotation[1][1] * rotation[2][2] - rotation[1][2] * rotation[2][1])
        - rotation[0][1] * (rotation[1][0] * rotation[2][2] - rotation[1][2] * rotation[2][0])
        + rotation[0][2] * (rotation[1][0] * rotation[2][1] - rotation[1][1] * rotation[2][0])
    )
    if not math.isclose(determinant, 1.0, abs_tol=1e-6):
        raise ValueError("Transform rotation must be right-handed with determinant +1.")


def _validate_covariance(matrix: PoseCovariance, size: int) -> None:
    if len(matrix) != size or any(len(row) != size for row in matrix):
        raise ValueError(f"Covariance must be a {size}x{size} matrix.")
    if any(not math.isfinite(value) for row in matrix for value in row):
        raise ValueError("Covariance values must be finite.")
    for row in range(size):
        if matrix[row][row] < 0:
            raise ValueError("Covariance diagonal must not be negative.")
        for column in range(row):
            if not math.isclose(matrix[row][column], matrix[column][row], abs_tol=1e-8):
                raise ValueError("Covariance must be symmetric.")


class RoboticsTransform(BaseModel):
    """Named ``parent_T_child`` rigid transform; translation is always meters."""

    model_config = ConfigDict(extra="forbid")

    parent_frame: str = Field(min_length=1, max_length=128)
    child_frame: str = Field(min_length=1, max_length=128)
    translation_unit: Literal["m"]
    matrix: Matrix4

    @model_validator(mode="after")
    def validate_rigid_transform(self) -> RoboticsTransform:
        if self.parent_frame == self.child_frame:
            raise ValueError("Transform parent and child frame must differ.")
        _validate_rigid_matrix(self.matrix)
        return self


class RoboticsConfigurationCreate(BaseModel):
    """Bind an approved camera calibration to a simulation world transform."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    station_id: str = Field(min_length=1, max_length=36)
    camera_id: str = Field(min_length=1, max_length=36)
    calibration_version_id: str = Field(min_length=1, max_length=36)
    world_T_camera: RoboticsTransform
    pixel_sigma_px: FiniteFloat = Field(gt=0, le=10)
    depth_sigma_m: FiniteFloat = Field(gt=0, le=1)
    max_observation_age_seconds: FiniteFloat = Field(default=2.0, gt=0, le=10)

    @model_validator(mode="after")
    def validate_frames_and_units(self) -> RoboticsConfigurationCreate:
        if (
            self.world_T_camera.parent_frame != "world"
            or self.world_T_camera.child_frame != "camera_optical"
        ):
            raise ValueError(
                "Extrinsic must be world_T_camera_optical mapping camera_optical into world."
            )
        return self


class CameraIntrinsicsSnapshot(BaseModel):
    """Pinhole camera matrix derived from the approved calibration registry entry."""

    model_config = ConfigDict(extra="forbid")

    fx_px: FiniteFloat = Field(gt=0)
    fy_px: FiniteFloat = Field(gt=0)
    cx_px: FiniteFloat
    cy_px: FiniteFloat
    image_width_px: int = Field(gt=0)
    image_height_px: int = Field(gt=0)
    distortion_coefficients: list[FiniteFloat] = Field(default_factory=list, max_length=14)


class RoboticsCalibrationProvenanceRead(BaseModel):
    """Approved registry lineage for the complete robotics calibration snapshot."""

    model_config = ConfigDict(extra="forbid")

    calibration_id: str
    calibration_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["approved"]
    station_id: str
    camera_id: str
    approved_at: datetime


class RoboticsCalibrationSnapshotRead(BaseModel):
    """Directly consumable sensor, transform, uncertainty, and provenance snapshot."""

    model_config = ConfigDict(extra="forbid")

    intrinsics: CameraIntrinsicsSnapshot
    world_T_camera: RoboticsTransform
    provenance: RoboticsCalibrationProvenanceRead
    pixel_sigma_px: FiniteFloat = Field(gt=0)
    depth_sigma_m: FiniteFloat = Field(gt=0)


class RoboticsConfigurationRead(BaseModel):
    """Persisted immutable configuration and calibration lineage."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    station_id: str
    camera_id: str
    calibration_version_id: str
    calibration_checksum: str
    calibration_snapshot_checksum: str
    configuration_checksum: str
    intrinsics: CameraIntrinsicsSnapshot
    world_T_camera: RoboticsTransform
    calibration_snapshot: RoboticsCalibrationSnapshotRead
    pixel_sigma_px: float
    depth_sigma_m: float
    max_observation_age_seconds: float
    created_by_id: str
    created_at: datetime
    updated_at: datetime


class RoboticsKeypoint(BaseModel):
    """Image point corresponding to one fixed benchmark-model landmark."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0, le=5)
    u_px: FiniteFloat = Field(ge=0)
    v_px: FiniteFloat = Field(ge=0)


class RoboticsJobCreate(BaseModel):
    """A simulation-only localization, pose benchmark, or picking request."""

    model_config = ConfigDict(extra="forbid")

    configuration_id: str = Field(min_length=1, max_length=36)
    task: Literal["object_localization", "pose_benchmark", "simulation_pick"]
    simulation_frame_id: str = Field(min_length=1, max_length=128)
    observed_at: datetime | None = None
    image_width_px: int | None = Field(default=None, gt=0)
    image_height_px: int | None = Field(default=None, gt=0)
    rgb_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    depth_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    depth_encoding: Literal["32FC1_m", "16UC1_mm"] | None = None
    bbox_xyxy_px: tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat] | None = None
    object_label: str | None = Field(default=None, min_length=1, max_length=128)
    benchmark_id: Literal["crystal_asymmetric_pyramid_v1"] | None = None
    keypoints: list[RoboticsKeypoint] = Field(default_factory=list, max_length=6)
    simulation_scene_id: Literal["panda_table_pick_v1"] | None = None
    simulation_seed: int = Field(default=0, ge=0, le=2**32 - 1)
    timeout_seconds: FiniteFloat = Field(default=90, gt=0, le=120)

    @field_validator("observed_at")
    @classmethod
    def require_aware_timestamp(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Observation timestamp must include a timezone.")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_task_input(self) -> RoboticsJobCreate:
        if self.task == "simulation_pick":
            self._validate_pick_request()
            return self
        self._validate_image_evidence()
        if self.task == "object_localization":
            self._validate_localization_input()
        else:
            self._validate_pose_input()
        return self

    def _validate_pick_request(self) -> None:
        if self.simulation_scene_id != PICK_SCENE_ID or self.object_label != POSE_BENCHMARK_ID:
            raise ValueError(
                "Simulation picking requires the supported Panda scene and target label."
            )
        image_inputs = (
            self.observed_at,
            self.image_width_px,
            self.image_height_px,
            self.rgb_sha256,
            self.depth_sha256,
            self.depth_encoding,
            self.bbox_xyxy_px,
            self.benchmark_id,
        )
        if any(value is not None for value in image_inputs) or self.keypoints:
            raise ValueError(
                "Simulation picking accepts no client-supplied image or pose evidence."
            )

    def _validate_image_evidence(self) -> None:
        if any(
            value is None
            for value in (
                self.observed_at,
                self.image_width_px,
                self.image_height_px,
                self.rgb_sha256,
                self.depth_sha256,
                self.depth_encoding,
            )
        ):
            raise ValueError("Localization and pose jobs require timestamped RGB-D image evidence.")

    def _validate_localization_input(self) -> None:
        if self.bbox_xyxy_px is None or self.object_label is None:
            raise ValueError("Localization job requires a labeled detection bounding box.")
        if self.benchmark_id is not None or self.keypoints:
            raise ValueError("Localization does not accept pose-model keypoints.")
        x1, y1, x2, y2 = self.bbox_xyxy_px
        if x1 < 0 or y1 < 0 or x2 <= x1 or y2 <= y1:
            raise ValueError("Detection box must have positive area and nonnegative pixels.")
        if self.image_width_px is None or self.image_height_px is None:
            raise ValueError("Localization job requires image dimensions.")
        if x2 > self.image_width_px or y2 > self.image_height_px:
            raise ValueError("Detection box must fit inside the submitted image dimensions.")

    def _validate_pose_input(self) -> None:
        if self.bbox_xyxy_px is not None or self.object_label is not None:
            raise ValueError("Pose jobs require model keypoints, not detection boxes.")
        if self.benchmark_id != POSE_BENCHMARK_ID or len(self.keypoints) != POSE_KEYPOINT_COUNT:
            raise ValueError(f"Pose job requires all six keypoints for {POSE_BENCHMARK_ID}.")
        if {item.index for item in self.keypoints} != set(range(POSE_KEYPOINT_COUNT)):
            raise ValueError("Pose keypoints must uniquely cover model indices 0 through 5.")
        if self.image_width_px is None or self.image_height_px is None:
            raise ValueError("Pose job requires image dimensions.")
        if any(
            item.u_px >= self.image_width_px or item.v_px >= self.image_height_px
            for item in self.keypoints
        ):
            raise ValueError("Pose keypoints must fit inside submitted image dimensions.")


class RoboticsLocalizationResult(BaseModel):
    """Depth-backed camera/world position and covariance in m and m²."""

    model_config = ConfigDict(extra="forbid")

    result_type: Literal["object_localization"]
    observed_at: datetime
    object_label: str = Field(min_length=1, max_length=128)
    world_frame: Literal["world"]
    camera_frame: Literal["camera_optical"]
    transform_direction: Literal["world_T_camera"]
    translation_unit: Literal["m"]
    point_camera_m: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    point_world_m: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    covariance_world_m2: Matrix3
    depth_sample_m: FiniteFloat = Field(gt=0)
    calibration_version_id: str
    calibration_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    calibration_snapshot_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("observed_at")
    @classmethod
    def require_aware_result_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Result timestamp must include a timezone.")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_result_covariance(self) -> RoboticsLocalizationResult:
        _validate_covariance(self.covariance_world_m2, 3)
        return self


class RoboticsPoseBenchmarkResult(BaseModel):
    """6D pose result for the one named simulation benchmark only."""

    model_config = ConfigDict(extra="forbid")

    result_type: Literal["pose_benchmark"]
    observed_at: datetime
    benchmark_id: Literal["crystal_asymmetric_pyramid_v1"]
    object_model_id: Literal["crystal_asymmetric_pyramid_v1"]
    camera_T_object: RoboticsTransform
    world_T_object: RoboticsTransform
    quaternion_xyzw: tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]
    quaternion_order: Literal["xyzw"]
    covariance_order: Literal["rotation_xyz_rad_then_translation_xyz_m"]
    pose_covariance_camera: PoseCovariance
    reprojection_rmse_px: FiniteFloat = Field(ge=0)
    calibration_version_id: str
    calibration_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    calibration_snapshot_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("observed_at")
    @classmethod
    def require_aware_pose_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Pose timestamp must include a timezone.")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_pose_result(self) -> RoboticsPoseBenchmarkResult:
        if (
            self.world_T_object.parent_frame != "world"
            or self.world_T_object.child_frame != "object"
        ):
            raise ValueError("Pose must use world_T_object with the named object frame.")
        if (
            self.camera_T_object.parent_frame != "camera_optical"
            or self.camera_T_object.child_frame != "object"
        ):
            raise ValueError(
                "Pose must include camera_T_object mapping object into camera_optical."
            )
        quaternion_norm = math.sqrt(sum(value * value for value in self.quaternion_xyzw))
        if not math.isclose(quaternion_norm, 1.0, abs_tol=1e-6):
            raise ValueError("Pose quaternion must be normalized in xyzw order.")
        _validate_covariance(self.pose_covariance_camera, 6)
        return self


class RoboticsPickEvidence(BaseModel):
    """Typed, timestamped evidence for one simulation picking workflow state."""

    model_config = ConfigDict(extra="forbid")

    stage: Literal[
        "observing",
        "estimating_pose",
        "planning",
        "executing",
        "verifying",
        "succeeded",
        "failed",
        "cancel_requested",
        "cancelled",
    ]
    occurred_at: datetime
    summary: str = Field(min_length=1, max_length=512)
    frame_id: str | None = Field(default=None, min_length=1, max_length=128)
    observed_at: datetime | None = None
    target_label: str | None = Field(default=None, min_length=1, max_length=128)
    target_visible: bool | None = None
    pose_world_object: RoboticsTransform | None = None
    pose_covariance_camera: PoseCovariance | None = None
    calibration_snapshot_checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    reprojection_rmse_px: FiniteFloat | None = Field(default=None, ge=0)
    reachable: bool | None = None
    planner_id: str | None = Field(default=None, min_length=1, max_length=128)
    planning_time_ms: FiniteFloat | None = Field(default=None, ge=0)
    trajectory_checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    controller_status: Literal["succeeded", "aborted", "cancelled", "rejected"] | None = None
    execution_time_ms: FiniteFloat | None = Field(default=None, ge=0)
    gripper_closed: bool | None = None
    grasp_verified: bool | None = None
    object_attached: bool | None = None
    following_error_m: FiniteFloat | None = Field(default=None, ge=0)
    scene_id: Literal["panda_table_pick_v1"] | None = None
    seed: int | None = Field(default=None, ge=0, le=2**32 - 1)
    duration_ms: FiniteFloat | None = Field(default=None, ge=0)
    error_code: (
        Literal[
            "occluded_target",
            "stale_frame",
            "pose_uncertain",
            "out_of_workspace",
            "unreachable",
            "plan_failed",
            "execution_failed",
            "grasp_failed",
            "timeout",
            "cancelled",
            "simulation_unavailable",
        ]
        | None
    ) = None

    @field_validator("occurred_at", "observed_at")
    @classmethod
    def require_aware_timestamp(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Picking evidence timestamps must include a timezone.")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_stage_evidence(self) -> RoboticsPickEvidence:
        validators = {
            "observing": self._validate_observation_evidence,
            "estimating_pose": self._validate_pose_evidence,
            "planning": self._validate_planning_evidence,
            "executing": self._validate_execution_evidence,
            "verifying": self._validate_verification_evidence,
            "succeeded": self._validate_success_evidence,
            "failed": self._validate_failure_evidence,
            "cancel_requested": self._validate_cancellation_evidence,
            "cancelled": self._validate_cancellation_evidence,
        }
        validators[self.stage]()
        return self

    def _validate_observation_evidence(self) -> None:
        if self.frame_id is None or self.observed_at is None or self.target_visible is None:
            raise ValueError("Observation evidence requires a frame, timestamp, and visibility.")

    def _validate_pose_evidence(self) -> None:
        if (
            self.frame_id is None
            or self.observed_at is None
            or self.pose_world_object is None
            or self.pose_covariance_camera is None
            or self.calibration_snapshot_checksum is None
            or self.reprojection_rmse_px is None
        ):
            raise ValueError("Pose evidence requires a pose, covariance, and calibration lineage.")
        if (
            self.pose_world_object.parent_frame != "world"
            or self.pose_world_object.child_frame != "object"
        ):
            raise ValueError("Picking pose evidence must use world_T_object.")
        _validate_covariance(self.pose_covariance_camera, 6)

    def _validate_planning_evidence(self) -> None:
        if self.reachable is None or self.planner_id is None or self.planning_time_ms is None:
            raise ValueError("Planning evidence requires reachability, planner, and duration.")
        if self.reachable and self.trajectory_checksum is None:
            raise ValueError("A reachable plan must include a trajectory checksum.")

    def _validate_execution_evidence(self) -> None:
        if (
            self.controller_status is None
            or self.execution_time_ms is None
            or self.gripper_closed is None
        ):
            raise ValueError("Execution evidence requires arm and gripper outcomes.")

    def _validate_verification_evidence(self) -> None:
        if (
            self.grasp_verified is None
            or self.object_attached is None
            or self.following_error_m is None
        ):
            raise ValueError("Verification evidence requires a measured post-action grasp outcome.")

    def _validate_success_evidence(self) -> None:
        if (
            self.grasp_verified is not True
            or self.object_attached is not True
            or self.scene_id is None
            or self.seed is None
            or self.duration_ms is None
        ):
            raise ValueError(
                "Success evidence requires verified grasp and simulation run metadata."
            )

    def _validate_failure_evidence(self) -> None:
        if self.error_code is None:
            raise ValueError("Failure evidence requires a typed error code.")

    def _validate_cancellation_evidence(self) -> None:
        if self.error_code not in {None, "cancelled"}:
            raise ValueError("Cancellation evidence has an invalid error code.")


class RoboticsSimulationPickResult(BaseModel):
    """Successful pick evidence tied to the supported simulation scene and stack."""

    model_config = ConfigDict(extra="forbid")

    result_type: Literal["simulation_pick"]
    target_label: Literal["crystal_asymmetric_pyramid_v1"]
    scene_id: Literal["panda_table_pick_v1"]
    stack_version: Literal["ros_jazzy_gazebo_harmonic_moveit2"]
    seed: int = Field(ge=0, le=2**32 - 1)
    started_at: datetime
    completed_at: datetime
    duration_ms: FiniteFloat = Field(ge=0)
    grasp_verified: Literal[True]
    evidence: list[RoboticsPickEvidence] = Field(min_length=6, max_length=6)

    @field_validator("started_at", "completed_at")
    @classmethod
    def require_aware_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Picking result timestamps must include a timezone.")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_success_evidence(self) -> RoboticsSimulationPickResult:
        expected = [
            "observing",
            "estimating_pose",
            "planning",
            "executing",
            "verifying",
            "succeeded",
        ]
        if [item.stage for item in self.evidence] != expected:
            raise ValueError("Successful pick result must include every ordered workflow stage.")
        if self.evidence[0].scene_id not in {None, self.scene_id}:
            raise ValueError("Pick evidence scene does not match the result scene.")
        if self.evidence[-1].scene_id != self.scene_id or self.evidence[-1].seed != self.seed:
            raise ValueError("Final pick evidence must match the scene and seed.")
        if self.completed_at < self.started_at:
            raise ValueError("Picking result completion cannot precede its start.")
        return self


RoboticsJobResult = Annotated[
    RoboticsLocalizationResult | RoboticsPoseBenchmarkResult | RoboticsSimulationPickResult,
    Field(discriminator="result_type"),
]


class RoboticsJobResultSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result: RoboticsJobResult


class RoboticsResultRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    job_id: str
    created_at: datetime
    result: RoboticsJobResult


class RoboticsJobRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    configuration_id: str
    configuration_checksum: str
    status: Literal[
        "queued",
        "claimed",
        "observing",
        "estimating_pose",
        "planning",
        "executing",
        "verifying",
        "cancel_requested",
        "cancelled",
        "succeeded",
        "completed",
        "failed",
    ]
    input: RoboticsJobCreate
    evidence: list[RoboticsPickEvidence] = Field(default_factory=list)
    result_id: str | None = None
    created_by_id: str
    created_at: datetime
    completed_at: datetime | None = None


class RoboticsJobTransition(BaseModel):
    """One compare-and-swap workflow state transition and its durable evidence."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[
        "observing",
        "estimating_pose",
        "planning",
        "executing",
        "verifying",
        "cancelled",
        "succeeded",
        "failed",
    ]
    evidence: RoboticsPickEvidence
    result: RoboticsSimulationPickResult | None = None
