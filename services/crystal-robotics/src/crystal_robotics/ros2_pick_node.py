"""ROS 2 worker that runs backend picking jobs only against the simulation profile."""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime
from typing import Any

import rclpy
from rclpy.node import Node
from rclpy.utilities import remove_ros_args

from crystal_robotics.backend_client import RoboticsApiError, RoboticsBackendClient
from crystal_robotics.contracts import RoboticsCalibration
from crystal_robotics.picking import (
    PickCommand,
    PickPolicy,
    PickState,
    PickWorkflowCancelled,
    PickWorkflowError,
    run_pick_workflow,
)
from crystal_robotics.ros2_pick_adapter import (
    MoveItGazeboPickPorts,
    SynchronizedSimulationCamera,
)

TERMINAL_STATUSES = frozenset({"cancelled", "completed", "failed", "succeeded"})


class SimulationPickingWorker(Node):
    """Poll backend jobs and execute only namespaced Gazebo/MoveIt actions."""

    def __init__(self) -> None:
        super().__init__("crystal_robotics_picking_worker")
        api_base_url = str(
            self.declare_parameter(
                "api_base_url",
                os.environ.get("CRYSTAL_ROBOTICS_API_BASE_URL", ""),
            ).value
        )
        access_token = os.environ.get("CRYSTAL_ROBOTICS_API_TOKEN", "")
        if not api_base_url or not access_token:
            raise ValueError(
                "Set CRYSTAL_ROBOTICS_API_BASE_URL and CRYSTAL_ROBOTICS_API_TOKEN "
                "for the simulation picking worker."
            )
        self._api = RoboticsBackendClient(api_base_url, access_token)
        self._camera = SynchronizedSimulationCamera(
            self,
            rgb_topic=str(self.declare_parameter("rgb_topic", "/simulation/camera/rgb").value),
            depth_topic=str(
                self.declare_parameter("depth_topic", "/simulation/camera/depth").value
            ),
            camera_info_topic=str(
                self.declare_parameter(
                    "camera_info_topic",
                    "/simulation/camera/camera_info",
                ).value
            ),
            detections_topic=str(
                self.declare_parameter(
                    "detections_topic",
                    "/simulation/camera/detections",
                ).value
            ),
        )
        for name, default in {
            "world_name": "panda_table",
            "target_entity_name": "pick_target",
            "planning_group": "panda_arm",
            "end_effector_link": "panda_hand_tcp",
            "planner_id": "RRTConnectkConfigDefault",
            "move_group_action": "/simulation/move_action",
            "execute_trajectory_action": "/simulation/execute_trajectory",
            "gripper_action": "/simulation/panda_hand_controller/gripper_cmd",
            "apply_planning_scene_service": "/simulation/apply_planning_scene",
            "set_entity_pose_service": "/simulation/world/panda_table/set_pose",
            "gripper_closed_position_m": 0.0,
            "gripper_max_effort_n": 20.0,
            "object_T_tool_translation_m": [0.04, 0.025, 0.10],
            "object_T_tool_quaternion_xyzw": [0.0, 1.0, 0.0, 0.0],
        }.items():
            self.declare_parameter(name, default)
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._poll_backend,
            name="crystal-simulation-picking",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def _poll_backend(self) -> None:
        while not self._stop.is_set() and rclpy.ok():
            try:
                for job in self._api.list_jobs():
                    if self._stop.is_set():
                        break
                    if job.get("task") == "simulation_pick" and job.get("status") == "queued":
                        try:
                            claimed = self._api.claim_job(str(job["id"]))
                        except RoboticsApiError as exc:
                            if exc.status_code == 409:
                                self.get_logger().debug(
                                    f"Picking job {job['id']} was claimed by another worker."
                                )
                                continue
                            raise
                        self._run_job(claimed)
            except RoboticsApiError as exc:
                self.get_logger().error(f"Robotics backend polling failed: {exc}")
            except Exception as exc:
                self.get_logger().error(f"Simulation picking worker failed: {exc}")
            self._stop.wait(1.0)

    def _run_job(self, job: dict[str, Any]) -> None:
        job_id = str(job["id"])
        event_history: list[dict[str, Any]] = []
        try:
            input_payload = PickCommand.model_validate(
                {
                    "job_id": job_id,
                    "target_label": job["input"]["object_label"],
                    "scene_id": job["input"]["simulation_scene_id"],
                    "seed": job["input"]["simulation_seed"],
                    "timeout_seconds": job["input"]["timeout_seconds"],
                }
            )
            configuration = self._api.get_configuration(str(job["configuration_id"]))
            calibration = RoboticsCalibration.model_validate(
                configuration["calibration_snapshot"]
            )
            observation_age = min(
                float(configuration["max_observation_age_seconds"]),
                2.0,
            )
            policy = PickPolicy(max_observation_age_seconds=observation_age)
            ports = MoveItGazeboPickPorts(self, self._camera, calibration, policy)
            cancellation_cache = {"checked_at": 0.0, "requested": False}

            def is_cancelled() -> bool:
                if time.monotonic() - cancellation_cache["checked_at"] >= 0.5:
                    current = self._api.get_job(job_id)
                    if self._stop.is_set() and current.get("status") not in TERMINAL_STATUSES | {
                        "cancel_requested"
                    }:
                        current = self._api.cancel_job(job_id)
                    cancellation_cache["checked_at"] = time.monotonic()
                    cancellation_cache["requested"] = current.get("status") in {
                        "cancel_requested",
                        "cancelled",
                    }
                return bool(cancellation_cache["requested"])

            def record(state: PickState, data: dict[str, object]) -> None:
                if state == PickState.CANCELLED:
                    current = self._api.get_job(job_id)
                    if current.get("status") == "cancelled":
                        return
                occurred_at = datetime.now(UTC)
                fields = dict(data)
                started_at = fields.pop("started_at", None)
                summary_override = fields.pop("summary", None)
                summary = (
                    str(summary_override)[:512]
                    if summary_override
                    else self._stage_summary(state, fields)
                )
                evidence = {
                    "stage": state.value,
                    "occurred_at": occurred_at.isoformat(),
                    "summary": summary,
                    **fields,
                }
                event_history.append(evidence)
                payload: dict[str, Any] = {
                    "status": state.value,
                    "evidence": evidence,
                }
                if state == PickState.SUCCEEDED:
                    payload["result"] = {
                        "result_type": "simulation_pick",
                        "target_label": input_payload.target_label,
                        "scene_id": input_payload.scene_id,
                        "stack_version": "ros_jazzy_gazebo_harmonic_moveit2",
                        "seed": input_payload.seed,
                        "started_at": started_at or occurred_at.isoformat(),
                        "completed_at": occurred_at.isoformat(),
                        "duration_ms": fields["duration_ms"],
                        "grasp_verified": True,
                        "evidence": event_history,
                    }
                try:
                    self._api.transition(job_id, payload)
                except RoboticsApiError as exc:
                    if exc.status_code == 409 and state not in {
                        PickState.FAILED,
                        PickState.CANCEL_REQUESTED,
                        PickState.CANCELLED,
                    }:
                        current = self._api.get_job(job_id)
                        if current.get("status") in {"cancel_requested", "cancelled"}:
                            raise PickWorkflowCancelled() from exc
                    raise

            run_pick_workflow(
                input_payload,
                ports=ports,
                policy=policy,
                record=record,
                is_cancelled=is_cancelled,
            )
            self.get_logger().info(
                f"Simulation picking job {job_id} completed with post-action verification."
            )
        except RoboticsApiError as exc:
            if exc.status_code == 409:
                self.get_logger().warning(
                    f"Picking job {job_id} was claimed or transitioned elsewhere."
                )
                return
            self.get_logger().error(f"Picking job {job_id} could not update the backend: {exc}")
            self._record_unexpected_failure(job_id, exc)
        except PickWorkflowError as exc:
            self.get_logger().warning(f"Picking job {job_id} failed: {exc}")
        except Exception as exc:
            self.get_logger().error(f"Picking job {job_id} failed unexpectedly: {exc}")
            self._record_unexpected_failure(job_id, exc)

    @staticmethod
    def _stage_summary(state: PickState, fields: dict[str, object]) -> str:
        summaries = {
            PickState.OBSERVING: "Synchronized target observation captured.",
            PickState.ESTIMATING_POSE: "Model-specific pose estimate passed uncertainty gates.",
            PickState.PLANNING: "MoveIt planning outcome recorded.",
            PickState.EXECUTING: "Simulation arm and gripper action outcome recorded.",
            PickState.VERIFYING: "Post-action object-following verification recorded.",
            PickState.SUCCEEDED: "Simulation picking workflow verified.",
            PickState.FAILED: str(fields.get("summary", "Simulation picking failed.")),
            PickState.CANCEL_REQUESTED: "Simulation picking cancellation requested.",
            PickState.CANCELLED: str(fields.get("summary", "Simulation picking cancelled.")),
        }
        return summaries[state][:512]

    def _record_unexpected_failure(self, job_id: str, error: Exception) -> None:
        try:
            current = self._api.get_job(job_id)
            if current.get("status") in TERMINAL_STATUSES:
                return
            evidence = {
                "stage": "failed",
                "occurred_at": datetime.now(UTC).isoformat(),
                "summary": "Simulation worker or transport failed before verified completion.",
                "error_code": "simulation_unavailable",
            }
            self._api.transition(
                job_id,
                {
                    "status": "failed",
                    "evidence": evidence,
                },
            )
        except RoboticsApiError as api_error:
            self.get_logger().error(
                f"Could not persist failure for picking job {job_id}: {api_error}"
            )


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=remove_ros_args(args=args))
    node = SimulationPickingWorker()
    try:
        rclpy.spin(node)
    finally:
        node.stop()
        node.destroy_node()
        rclpy.shutdown()
