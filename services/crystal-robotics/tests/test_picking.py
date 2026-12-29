from __future__ import annotations

from datetime import UTC, datetime, timedelta

import cv2
import numpy as np
import pytest

from crystal_robotics.contracts import (
    CalibrationProvenance,
    CameraIntrinsics,
    RigidTransform,
    RoboticsCalibration,
    SimulationRgbdFrame,
    robotics_calibration_checksum,
)
from crystal_robotics.picking import (
    PickCommand,
    PickExecution,
    PickObservation,
    PickPlan,
    PickPolicy,
    PickState,
    PickVerification,
    PickWorkflowError,
    run_pick_workflow,
    seeded_target_pose,
)
from crystal_robotics.pose import BENCHMARK_ID, POSE_BENCHMARKS, ModelKeypoint

NOW = datetime.now(UTC)
INTRINSICS = CameraIntrinsics(
    fx_px=700,
    fy_px=700,
    cx_px=320,
    cy_px=240,
    image_width_px=640,
    image_height_px=480,
)


def _observation(*, observed_at: datetime = NOW, camera_x_m: float = 0.4) -> PickObservation:
    transform = RigidTransform(
        parent_frame="world",
        child_frame="camera_optical",
        matrix=[
            [1, 0, 0, camera_x_m],
            [0, 1, 0, 0],
            [0, 0, 1, -0.7],
            [0, 0, 0, 1],
        ],
    )
    provenance = CalibrationProvenance(
        calibration_id="calibration-1",
        calibration_checksum="a" * 64,
        snapshot_checksum="0" * 64,
        status="approved",
        station_id="station-1",
        camera_id="camera-1",
        approved_at=NOW - timedelta(minutes=1),
    )
    provenance.snapshot_checksum = robotics_calibration_checksum(
        intrinsics=INTRINSICS,
        world_T_camera=transform,
        pixel_sigma_px=0.5,
        depth_sigma_m=0.01,
        provenance=provenance,
    )
    calibration = RoboticsCalibration(
        intrinsics=INTRINSICS,
        world_T_camera=transform,
        provenance=provenance,
        pixel_sigma_px=0.5,
        depth_sigma_m=0.01,
    )
    frame = SimulationRgbdFrame(
        frame_id="sim-camera:frame-1",
        observed_at=observed_at,
        rgb8=np.zeros((480, 640, 3), dtype=np.uint8),
        depth_m=np.ones((480, 640), dtype=np.float32),
        depth_encoding="32FC1_m",
        calibration=calibration,
    )
    object_points = POSE_BENCHMARKS[BENCHMARK_ID]
    matrix = np.array([[700.0, 0, 320], [0, 700.0, 240], [0, 0, 1]])
    projected, _ = cv2.projectPoints(
        object_points,
        np.zeros(3),
        np.array([[0.0], [0.0], [1.0]]),
        matrix,
        None,
    )
    keypoints = [
        ModelKeypoint(index=index, u_px=float(point[0]), v_px=float(point[1]))
        for index, point in enumerate(projected.reshape(-1, 2))
    ]
    return PickObservation(frame=frame, keypoints=keypoints)


class FakePickPorts:
    def __init__(
        self,
        *,
        observation: PickObservation | None = None,
        reachable: bool = True,
        gripper_closed: bool = True,
        verification: PickVerification | None = None,
        observe_hook=None,
    ) -> None:
        self.observation = observation or _observation()
        self.reachable = reachable
        self.gripper_closed = gripper_closed
        self.verification = verification or PickVerification(True, True, 0.005)
        self.observe_hook = observe_hook
        self.scene_prepared = False
        self.planned = False
        self.executed = False

    def prepare_scene(self, scene_id, seed, *, timeout_seconds, is_cancelled):
        self.scene_prepared = scene_id == "panda_table_pick_v1" and seed == 23

    def observe(self, target_label, *, timeout_seconds, is_cancelled):
        if self.observe_hook:
            self.observe_hook()
        return self.observation

    def plan(self, pose, *, timeout_seconds, is_cancelled):
        self.planned = True
        return PickPlan(self.reachable, "ompl", 12.5, "b" * 64)

    def execute_pick(self, plan, pose, *, lift_distance_m, timeout_seconds, is_cancelled):
        self.executed = True
        return PickExecution("succeeded", 35.0, self.gripper_closed)

    def verify_grasp(self, before, *, timeout_seconds, is_cancelled):
        return self.verification


def _run(ports, *, record=None, is_cancelled=lambda: False, now=lambda: NOW, **kwargs):
    events = []

    def record_event(state, data):
        events.append((state, data))
        if record:
            record(state, data)

    result = run_pick_workflow(
        PickCommand(
            job_id="job-1",
            target_label=BENCHMARK_ID,
            scene_id="panda_table_pick_v1",
            seed=23,
        ),
        ports=ports,
        policy=PickPolicy(),
        record=record_event,
        is_cancelled=is_cancelled,
        now=now,
        **kwargs,
    )
    return result, events


def test_pick_workflow_gates_success_on_pose_plan_execution_and_observed_grasp() -> None:
    ports = FakePickPorts()
    result, events = _run(ports)

    assert [state for state, _ in events] == [
        PickState.OBSERVING,
        PickState.ESTIMATING_POSE,
        PickState.PLANNING,
        PickState.EXECUTING,
        PickState.VERIFYING,
        PickState.SUCCEEDED,
    ]
    assert events[1][1]["frame_id"] == "sim-camera:frame-1"
    assert events[2][1]["trajectory_checksum"] == "b" * 64
    assert result["seed"] == 23
    assert result["grasp_verified"] is True
    assert ports.scene_prepared
    assert ports.executed


@pytest.mark.parametrize(
    ("ports", "expected_code", "last_state"),
    [
        (
            FakePickPorts(observation=_observation(camera_x_m=1.0)),
            "out_of_workspace",
            PickState.FAILED,
        ),
        (FakePickPorts(reachable=False), "unreachable", PickState.FAILED),
        (
            FakePickPorts(
                observation=PickObservation(
                    frame=_observation().frame,
                    keypoints=[],
                    visible=False,
                )
            ),
            "occluded_target",
            PickState.FAILED,
        ),
        (
            FakePickPorts(gripper_closed=False),
            "execution_failed",
            PickState.FAILED,
        ),
        (
            FakePickPorts(verification=PickVerification(False, False, 0.2)),
            "grasp_failed",
            PickState.FAILED,
        ),
        (
            FakePickPorts(observation=_observation(observed_at=NOW - timedelta(seconds=3))),
            "stale_frame",
            PickState.FAILED,
        ),
    ],
)
def test_pick_workflow_fails_closed_for_unsafe_or_failed_scenarios(
    ports: FakePickPorts, expected_code: str, last_state: PickState
) -> None:
    events = []
    with pytest.raises(PickWorkflowError) as error:
        run_pick_workflow(
            PickCommand(
                job_id="job-1",
                target_label=BENCHMARK_ID,
                scene_id="panda_table_pick_v1",
                seed=23,
            ),
            ports=ports,
            policy=PickPolicy(),
            record=lambda state, data: events.append((state, data)),
            is_cancelled=lambda: False,
            now=lambda: NOW,
        )
    assert error.value.code == expected_code
    assert events[-1][0] == last_state
    if expected_code == "out_of_workspace":
        assert not ports.planned
    if expected_code in {"unreachable", "occluded_target"}:
        assert not ports.executed
    if expected_code == "occluded_target":
        assert not ports.planned


def test_pick_workflow_obeys_cancellation_and_deadline() -> None:
    cancellation = {"requested": False}
    events = []

    def request_cancel_after_observation(state, _data):
        if state == PickState.OBSERVING:
            cancellation["requested"] = True

    ports = FakePickPorts()
    with pytest.raises(PickWorkflowError, match="cancelled"):
        run_pick_workflow(
            PickCommand(
                job_id="job-1",
                target_label=BENCHMARK_ID,
                scene_id="panda_table_pick_v1",
                seed=23,
            ),
            ports=ports,
            policy=PickPolicy(),
            record=lambda state, data: (
                events.append((state, data)),
                request_cancel_after_observation(state, data),
            ),
            is_cancelled=lambda: cancellation["requested"],
            now=lambda: NOW,
        )
    assert events[-1][0] == PickState.CANCELLED
    assert not ports.planned

    clock = {"value": 0.0}
    timed_ports = FakePickPorts(observe_hook=lambda: clock.update(value=2.0))
    with pytest.raises(PickWorkflowError, match="deadline"):
        run_pick_workflow(
            PickCommand(
                job_id="job-1",
                target_label=BENCHMARK_ID,
                scene_id="panda_table_pick_v1",
                seed=23,
                timeout_seconds=1,
            ),
            ports=timed_ports,
            policy=PickPolicy(),
            record=lambda _state, _data: None,
            is_cancelled=lambda: False,
            now=lambda: NOW,
            monotonic=lambda: clock["value"],
        )


def test_seeded_target_pose_is_deterministic_and_stays_in_workspace() -> None:
    first = seeded_target_pose(23)
    assert first == seeded_target_pose(23)
    assert first != seeded_target_pose(24)
    policy = PickPolicy()
    for seed in range(100):
        pose = seeded_target_pose(seed)
        position = (pose.x_m, pose.y_m, pose.z_m)
        assert all(
            low <= value <= high
            for value, low, high in zip(
                position, policy.workspace_min_m, policy.workspace_max_m, strict=True
            )
        )
        quaternion = pose.as_xyzw_quaternion()
        assert np.isclose(float(np.linalg.norm(quaternion)), 1.0, atol=1e-9)
        assert np.isclose(float(quaternion[3]), np.cos(pose.yaw_rad / 2.0), atol=1e-9)
    with pytest.raises(ValueError, match="seed"):
        seeded_target_pose(-1)


@pytest.mark.parametrize("error", [float("nan"), float("inf"), -0.01])
def test_nonfinite_or_negative_grasp_feedback_cannot_report_success(error):
    observed = []
    ports = FakePickPorts(verification=PickVerification(True, True, error))
    with pytest.raises(PickWorkflowError, match="Post-action"):
        _run(ports, record=lambda state, data: observed.append(state))
    assert observed[-1] == PickState.FAILED
    assert PickState.SUCCEEDED not in observed


def test_unexpected_adapter_failure_records_a_terminal_failure():
    ports = FakePickPorts(observe_hook=lambda: (_ for _ in ()).throw(RuntimeError("sensor failed")))
    states = []
    with pytest.raises(PickWorkflowError, match="adapter failed"):
        _run(ports, record=lambda state, data: states.append(state))
    assert states == [PickState.FAILED]
