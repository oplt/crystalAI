"""Fail-closed simulation picking state machine, independent of ROS transport."""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from crystal_robotics.contracts import SimulationRgbdFrame
from crystal_robotics.pose import ModelKeypoint, PoseEstimate, estimate_benchmark_pose


class PickState(StrEnum):
    OBSERVING = "observing"
    ESTIMATING_POSE = "estimating_pose"
    PLANNING = "planning"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"


TERMINAL_PICK_STATES = frozenset((PickState.SUCCEEDED, PickState.FAILED, PickState.CANCELLED))


class PickPolicy(BaseModel):
    """Simulation-only, server-controlled workspace and uncertainty limits."""

    model_config = ConfigDict(extra="forbid")

    workspace_min_m: tuple[float, float, float] = (0.25, -0.35, 0.025)
    workspace_max_m: tuple[float, float, float] = (0.65, 0.35, 0.55)
    max_translation_sigma_m: float = Field(default=0.015, gt=0, le=0.05)
    max_rotation_sigma_rad: float = Field(default=0.15, gt=0, le=0.5)
    max_reprojection_rmse_px: float = Field(default=3.0, gt=0, le=10)
    max_grasp_following_error_m: float = Field(default=0.03, gt=0, le=0.1)
    lift_distance_m: float = Field(default=0.08, gt=0.02, le=0.2)
    max_observation_age_seconds: float = Field(default=1.0, gt=0, le=2)

    @model_validator(mode="after")
    def validate_workspace(self) -> PickPolicy:
        if not np.isfinite([*self.workspace_min_m, *self.workspace_max_m]).all():
            raise ValueError("Picking workspace bounds must be finite.")
        if any(
            low >= high
            for low, high in zip(self.workspace_min_m, self.workspace_max_m, strict=True)
        ):
            raise ValueError("Picking workspace bounds must have positive extent.")
        return self


class PickCommand(BaseModel):
    """Bounded request for one fixed-model simulation pick attempt."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(min_length=1, max_length=36)
    target_label: str = Field(min_length=1, max_length=128)
    scene_id: str = Field(min_length=1, max_length=128)
    seed: int = Field(ge=0, le=2**32 - 1)
    timeout_seconds: float = Field(default=90, gt=0, le=120)


class SeededTargetPose(BaseModel):
    """Deterministic table placement for the target in the fixed simulation scene."""

    model_config = ConfigDict(extra="forbid")

    x_m: float = Field(allow_inf_nan=False)
    y_m: float = Field(allow_inf_nan=False)
    z_m: float = Field(allow_inf_nan=False)
    yaw_rad: float = Field(allow_inf_nan=False)

    def as_xyzw_quaternion(self) -> tuple[float, float, float, float]:
        return (0.0, 0.0, float(np.sin(self.yaw_rad / 2.0)), float(np.cos(self.yaw_rad / 2.0)))


def seeded_target_pose(seed: int) -> SeededTargetPose:
    """Derive one reproducible in-workspace target placement from the job seed."""

    if not 0 <= seed <= 2**32 - 1:
        raise ValueError("Simulation seed must be an unsigned 32-bit integer.")
    generator = np.random.default_rng(seed)
    yaw = float(generator.uniform(-0.7, 0.7))
    x_m = float(generator.uniform(0.35, 0.55))
    y_m = float(generator.uniform(-0.15, 0.15))
    return SeededTargetPose(x_m=x_m, y_m=y_m, z_m=0.03, yaw_rad=yaw)


@dataclass(frozen=True)
class PickObservation:
    frame: SimulationRgbdFrame
    keypoints: list[ModelKeypoint]
    visible: bool = True


@dataclass(frozen=True)
class PickPlan:
    reachable: bool
    planner_id: str
    planning_time_ms: float
    trajectory_checksum: str | None
    opaque_trajectory: object | None = None


@dataclass(frozen=True)
class PickExecution:
    controller_status: str
    execution_time_ms: float
    gripper_closed: bool


@dataclass(frozen=True)
class PickVerification:
    grasp_verified: bool
    object_attached: bool
    following_error_m: float | None


class PickPorts(Protocol):
    """Simulation adapter operations; physical-actuation adapters are not accepted."""

    def prepare_scene(
        self,
        scene_id: str,
        seed: int,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> None: ...

    def observe(
        self,
        target_label: str,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickObservation: ...

    def plan(
        self,
        pose: PoseEstimate,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickPlan: ...

    def execute_pick(
        self,
        plan: PickPlan,
        pose: PoseEstimate,
        *,
        lift_distance_m: float,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickExecution: ...

    def verify_grasp(
        self,
        before: PoseEstimate,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickVerification: ...


class PickWorkflowError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class PickWorkflowCancelled(PickWorkflowError):
    def __init__(self) -> None:
        super().__init__("cancelled", "Simulation pick was cancelled.")


EvidenceCallback = Callable[[PickState, dict[str, object]], None]
CancellationCheck = Callable[[], bool]


def _pose_evidence(pose: PoseEstimate, *, frame_id: str) -> dict[str, object]:
    return {
        "frame_id": frame_id,
        "observed_at": pose.observed_at.isoformat(),
        "target_visible": True,
        "pose_world_object": pose.world_T_object.model_dump(mode="json"),
        "pose_covariance_camera": pose.pose_covariance_camera,
        "calibration_snapshot_checksum": pose.calibration_snapshot_checksum,
        "reprojection_rmse_px": pose.reprojection_rmse_px,
    }


def _check_pose(pose: PoseEstimate, policy: PickPolicy) -> None:
    if pose.reprojection_rmse_px > policy.max_reprojection_rmse_px:
        raise PickWorkflowError(
            "pose_uncertain",
            "Pose reprojection error exceeds the simulation pick limit.",
        )
    covariance = np.asarray(pose.pose_covariance_camera, dtype=np.float64)
    translation_sigma = float(np.sqrt(np.linalg.eigvalsh(covariance[3:, 3:]).max()))
    rotation_sigma = float(np.sqrt(np.linalg.eigvalsh(covariance[:3, :3]).max()))
    if (
        not np.isfinite([translation_sigma, rotation_sigma]).all()
        or translation_sigma > policy.max_translation_sigma_m
        or rotation_sigma > policy.max_rotation_sigma_rad
    ):
        raise PickWorkflowError(
            "pose_uncertain",
            "Pose uncertainty exceeds the simulation pick limits.",
        )
    position = np.asarray(pose.world_T_object.matrix, dtype=np.float64)[:3, 3]
    if np.any(position < policy.workspace_min_m) or np.any(position > policy.workspace_max_m):
        raise PickWorkflowError(
            "out_of_workspace",
            "Estimated target pose is outside the configured simulation workspace.",
        )


def _trajectory_checksum(plan: PickPlan) -> str:
    if plan.trajectory_checksum and re.fullmatch(r"[0-9a-f]{64}", plan.trajectory_checksum):
        return plan.trajectory_checksum
    if plan.opaque_trajectory is None:
        raise PickWorkflowError("plan_failed", "Planner did not return an executable trajectory.")
    return hashlib.sha256(repr(plan.opaque_trajectory).encode("utf-8")).hexdigest()


def run_pick_workflow(
    command: PickCommand,
    *,
    ports: PickPorts,
    policy: PickPolicy,
    record: EvidenceCallback,
    is_cancelled: CancellationCheck,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, object]:
    """Run observe → estimate → plan → execute → verify with bounded fail-closed gates."""

    started = monotonic()
    started_at = now()
    deadline = started + command.timeout_seconds

    def remaining() -> float:
        value = deadline - monotonic()
        if value <= 0:
            raise PickWorkflowError("timeout", "Simulation pick exceeded its deadline.")
        if is_cancelled():
            raise PickWorkflowCancelled()
        return value

    try:
        ports.prepare_scene(
            command.scene_id,
            command.seed,
            timeout_seconds=remaining(),
            is_cancelled=is_cancelled,
        )
        observation = ports.observe(
            command.target_label,
            timeout_seconds=remaining(),
            is_cancelled=is_cancelled,
        )
        record(
            PickState.OBSERVING,
            {
                "frame_id": observation.frame.frame_id,
                "target_visible": observation.visible,
                "target_label": command.target_label,
                "observed_at": observation.frame.observed_at.isoformat(),
            },
        )
        if not observation.visible:
            raise PickWorkflowError("occluded_target", "Target is not visible in the RGB-D frame.")
        remaining()
        try:
            pose = estimate_benchmark_pose(
                observation.frame,
                benchmark_id="crystal_asymmetric_pyramid_v1",
                keypoints=observation.keypoints,
                now=now(),
                max_age_seconds=policy.max_observation_age_seconds,
            )
        except ValueError as exc:
            message = str(exc)
            code = "stale_frame" if "stale" in message or "future" in message else "pose_uncertain"
            raise PickWorkflowError(code, message) from exc
        _check_pose(pose, policy)
        record(
            PickState.ESTIMATING_POSE,
            _pose_evidence(pose, frame_id=observation.frame.frame_id),
        )

        plan = ports.plan(
            pose,
            timeout_seconds=remaining(),
            is_cancelled=is_cancelled,
        )
        plan_data: dict[str, object] = {
            "reachable": plan.reachable,
            "planner_id": plan.planner_id,
            "planning_time_ms": plan.planning_time_ms,
        }
        if plan.reachable:
            plan_data["trajectory_checksum"] = _trajectory_checksum(plan)
        record(PickState.PLANNING, plan_data)
        if not plan.reachable:
            raise PickWorkflowError("unreachable", "MoveIt could not plan a collision-free grasp.")

        execution = ports.execute_pick(
            plan,
            pose,
            lift_distance_m=policy.lift_distance_m,
            timeout_seconds=remaining(),
            is_cancelled=is_cancelled,
        )
        record(
            PickState.EXECUTING,
            {
                "controller_status": execution.controller_status,
                "execution_time_ms": execution.execution_time_ms,
                "gripper_closed": execution.gripper_closed,
                "lift_distance_m": policy.lift_distance_m,
            },
        )
        if execution.controller_status != "succeeded" or execution.gripper_closed is not True:
            raise PickWorkflowError("execution_failed", "Simulation arm or gripper action failed.")

        verification = ports.verify_grasp(
            pose,
            timeout_seconds=remaining(),
            is_cancelled=is_cancelled,
        )
        if (
            type(verification.grasp_verified) is not bool
            or type(verification.object_attached) is not bool
            or (
                verification.following_error_m is not None
                and (
                    isinstance(verification.following_error_m, bool)
                    or not math.isfinite(verification.following_error_m)
                    or verification.following_error_m < 0
                )
            )
        ):
            raise PickWorkflowError("grasp_failed", "Post-action grasp feedback is invalid.")
        record(
            PickState.VERIFYING,
            {
                "grasp_verified": verification.grasp_verified,
                "object_attached": verification.object_attached,
                "following_error_m": verification.following_error_m,
            },
        )
        if (
            verification.grasp_verified is not True
            or verification.object_attached is not True
            or verification.following_error_m is None
            or not math.isfinite(verification.following_error_m)
            or verification.following_error_m < 0
            or verification.following_error_m > policy.max_grasp_following_error_m
        ):
            raise PickWorkflowError(
                "grasp_failed",
                "Post-action observation did not verify that the object followed the gripper.",
            )
        remaining()
        report = {
            "scene_id": command.scene_id,
            "seed": command.seed,
            "started_at": started_at.isoformat(),
            "duration_ms": (monotonic() - started) * 1000,
            "grasp_verified": True,
            "object_attached": True,
        }
        record(PickState.SUCCEEDED, report)
        return report
    except PickWorkflowCancelled as exc:
        record(PickState.CANCELLED, {"error_code": exc.code, "summary": str(exc)})
        raise
    except PickWorkflowError as exc:
        record(PickState.FAILED, {"error_code": exc.code, "summary": str(exc)})
        raise
    except Exception as exc:
        record(
            PickState.FAILED,
            {"error_code": "simulation_unavailable", "summary": "Simulation adapter failed."},
        )
        raise PickWorkflowError("simulation_unavailable", "Simulation adapter failed.") from exc
