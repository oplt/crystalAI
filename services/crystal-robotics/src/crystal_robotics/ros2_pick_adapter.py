"""Gazebo Harmonic and MoveIt 2 adapters for the fixed Panda simulation profile."""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

import numpy as np
from action_msgs.msg import GoalStatus
from control_msgs.action import GripperCommand
from geometry_msgs.msg import PoseStamped
from message_filters import ApproximateTimeSynchronizer, Subscriber
from moveit_msgs.action import ExecuteTrajectory, MoveGroup
from moveit_msgs.msg import (
    AllowedCollisionEntry,
    AttachedCollisionObject,
    BoundingVolume,
    CollisionObject,
    Constraints,
    MoveItErrorCodes,
    OrientationConstraint,
    PlanningScene,
    PositionConstraint,
)
from moveit_msgs.srv import ApplyPlanningScene
from rclpy.action import ActionClient
from rclpy.clock_type import ClockType
from rclpy.duration import Duration
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.serialization import serialize_message
from rclpy.time import Time
from ros_gz_interfaces.srv import SetEntityPose
from sensor_msgs.msg import CameraInfo, Image
from shape_msgs.msg import SolidPrimitive
from tf2_ros import Buffer, TransformListener
from vision_msgs.msg import Detection2DArray

from crystal_robotics.contracts import RigidTransform, RoboticsCalibration
from crystal_robotics.picking import (
    PickExecution,
    PickObservation,
    PickPlan,
    PickPolicy,
    PickPorts,
    PickVerification,
    PickWorkflowCancelled,
    PickWorkflowError,
    seeded_target_pose,
)
from crystal_robotics.pose import ModelKeypoint, PoseEstimate, estimate_benchmark_pose
from crystal_robotics.ros2_adapter import (
    simulation_frame_from_ros,
    validate_detection_context,
    validate_transform_timestamp,
)

PICK_TARGET_MODEL = "pick_target"
TABLE_COLLISION_ID = "panda_table"
TOUCH_LINKS = ("panda_hand", "panda_leftfinger", "panda_rightfinger")


def _stamp_seconds(message: object) -> float:
    stamp = getattr(getattr(message, "header", None), "stamp", None)
    if stamp is None:
        raise ValueError("Synchronized simulation message is missing its timestamp.")
    seconds = int(getattr(stamp, "sec", -1))
    nanoseconds = int(getattr(stamp, "nanosec", -1))
    if seconds < 0 or not 0 <= nanoseconds < 1_000_000_000:
        raise ValueError("Synchronized simulation message has an invalid timestamp.")
    return seconds + nanoseconds / 1_000_000_000


def _matrix_to_pose(matrix: np.ndarray, pose: PoseStamped) -> None:
    pose.pose.position.x = float(matrix[0, 3])
    pose.pose.position.y = float(matrix[1, 3])
    pose.pose.position.z = float(matrix[2, 3])
    rotation = matrix[:3, :3]
    trace = float(np.trace(rotation))
    if trace > 0:
        scale = math.sqrt(trace + 1.0) * 2
        quaternion = (
            (rotation[2, 1] - rotation[1, 2]) / scale,
            (rotation[0, 2] - rotation[2, 0]) / scale,
            (rotation[1, 0] - rotation[0, 1]) / scale,
            0.25 * scale,
        )
    elif rotation[0, 0] > rotation[1, 1] and rotation[0, 0] > rotation[2, 2]:
        scale = math.sqrt(1.0 + rotation[0, 0] - rotation[1, 1] - rotation[2, 2]) * 2
        quaternion = (
            0.25 * scale,
            (rotation[0, 1] + rotation[1, 0]) / scale,
            (rotation[0, 2] + rotation[2, 0]) / scale,
            (rotation[2, 1] - rotation[1, 2]) / scale,
        )
    elif rotation[1, 1] > rotation[2, 2]:
        scale = math.sqrt(1.0 + rotation[1, 1] - rotation[0, 0] - rotation[2, 2]) * 2
        quaternion = (
            (rotation[0, 1] + rotation[1, 0]) / scale,
            0.25 * scale,
            (rotation[1, 2] + rotation[2, 1]) / scale,
            (rotation[0, 2] - rotation[2, 0]) / scale,
        )
    else:
        scale = math.sqrt(1.0 + rotation[2, 2] - rotation[0, 0] - rotation[1, 1]) * 2
        quaternion = (
            (rotation[0, 2] + rotation[2, 0]) / scale,
            (rotation[1, 2] + rotation[2, 1]) / scale,
            0.25 * scale,
            (rotation[1, 0] - rotation[0, 1]) / scale,
        )
    (
        pose.pose.orientation.x,
        pose.pose.orientation.y,
        pose.pose.orientation.z,
        pose.pose.orientation.w,
    ) = quaternion


def _transform_matrix(transform: object) -> np.ndarray:
    translation = transform.transform.translation
    rotation = transform.transform.rotation
    x, y, z, w = rotation.x, rotation.y, rotation.z, rotation.w
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ],
        dtype=np.float64,
    )
    matrix[:3, 3] = [translation.x, translation.y, translation.z]
    return matrix


class SynchronizedSimulationCamera:
    """Caches only ROS messages synchronized to the simulation camera clock."""

    def __init__(
        self,
        node: Node,
        *,
        rgb_topic: str,
        depth_topic: str,
        camera_info_topic: str,
        detections_topic: str,
    ) -> None:
        self._node = node
        self._condition = threading.Condition()
        self._sequence = 0
        self._messages: tuple[Image, Image, CameraInfo, Detection2DArray] | None = None
        topics = (rgb_topic, depth_topic, camera_info_topic, detections_topic)
        if any(not topic.startswith("/simulation/") for topic in topics):
            raise ValueError("Simulation camera topics must stay under /simulation/.")
        subscribers = [
            Subscriber(node, Image, rgb_topic, qos_profile=qos_profile_sensor_data),
            Subscriber(node, Image, depth_topic, qos_profile=qos_profile_sensor_data),
            Subscriber(node, CameraInfo, camera_info_topic, qos_profile=qos_profile_sensor_data),
            Subscriber(
                node, Detection2DArray, detections_topic, qos_profile=qos_profile_sensor_data
            ),
        ]
        self._synchronizer = ApproximateTimeSynchronizer(
            subscribers,
            queue_size=10,
            slop=0.05,
            allow_headerless=False,
        )
        self._synchronizer.registerCallback(self._on_observation)

    def _on_observation(
        self,
        rgb: Image,
        depth: Image,
        info: CameraInfo,
        detections: Detection2DArray,
    ) -> None:
        try:
            sensor_times = [_stamp_seconds(message) for message in (rgb, depth, info)]
            detection_time = _stamp_seconds(detections)
            if max(sensor_times + [detection_time]) - min(sensor_times + [detection_time]) > 0.05:
                raise ValueError("Detector results are not synchronized with the RGB-D frame.")
            with self._condition:
                self._sequence += 1
                self._messages = (rgb, depth, info, detections)
                self._condition.notify_all()
        except (TypeError, ValueError) as exc:
            self._node.get_logger().warning(f"Rejected simulation observation: {exc}")

    def observe(
        self,
        target_label: str,
        calibration: RoboticsCalibration,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickObservation:
        deadline = time.monotonic() + timeout_seconds
        with self._condition:
            initial_sequence = self._sequence
            while self._sequence <= initial_sequence or self._messages is None:
                if is_cancelled():
                    raise PickWorkflowCancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise PickWorkflowError(
                        "timeout",
                        "Timed out waiting for a fresh simulation frame.",
                    )
                self._condition.wait(min(remaining, 0.1))
            rgb, depth, info, detections = self._messages
            sequence = self._sequence

        stamp = rgb.header.stamp
        frame = simulation_frame_from_ros(
            rgb,
            depth,
            info,
            calibration=calibration,
            frame_id=f"{calibration.provenance.camera_id}:{stamp.sec}:{stamp.nanosec}:{sequence}",
        )
        validate_detection_context(detections, frame)
        keypoints_by_index: dict[int, ModelKeypoint] = {}
        prefix = f"{target_label}/keypoint/"
        duplicate_or_invalid = False
        for detection in detections.detections:
            for result in detection.results:
                class_id = str(result.hypothesis.class_id)
                if not class_id.startswith(prefix):
                    continue
                index_text = class_id.removeprefix(prefix)
                if not index_text.isdecimal():
                    continue
                index = int(index_text)
                if index not in range(6) or index in keypoints_by_index:
                    duplicate_or_invalid = True
                    break
                center = detection.bbox.center.position
                keypoints_by_index[index] = ModelKeypoint(
                    index=index,
                    u_px=float(center.x),
                    v_px=float(center.y),
                )
            if duplicate_or_invalid:
                break
        if duplicate_or_invalid:
            keypoints_by_index.clear()
        complete = set(keypoints_by_index) == set(range(6))
        return PickObservation(
            frame=frame,
            keypoints=[keypoints_by_index[index] for index in sorted(keypoints_by_index)],
            visible=complete,
        )


class MoveItGazeboPickPorts(PickPorts):
    """Simulation-only MoveGroup, ExecuteTrajectory, gripper, Gazebo and TF adapter."""

    def __init__(
        self,
        node: Node,
        camera: SynchronizedSimulationCamera,
        calibration: RoboticsCalibration,
        policy: PickPolicy,
    ) -> None:
        self._node = node
        self._camera = camera
        self._calibration = calibration
        self._policy = policy
        self._world_name = str(node.get_parameter("world_name").value)
        self._entity_name = str(node.get_parameter("target_entity_name").value)
        self._planning_group = str(node.get_parameter("planning_group").value)
        self._end_effector_link = str(node.get_parameter("end_effector_link").value)
        self._planner_id = str(node.get_parameter("planner_id").value)
        self._move_action_name = str(node.get_parameter("move_group_action").value)
        self._execute_action_name = str(node.get_parameter("execute_trajectory_action").value)
        self._gripper_action_name = str(node.get_parameter("gripper_action").value)
        self._scene_service_name = str(node.get_parameter("apply_planning_scene_service").value)
        self._set_pose_service_name = str(node.get_parameter("set_entity_pose_service").value)
        self._gripper_closed_position_m = float(
            node.get_parameter("gripper_closed_position_m").value
        )
        self._gripper_max_effort_n = float(node.get_parameter("gripper_max_effort_n").value)
        endpoint_names = (
            self._move_action_name,
            self._execute_action_name,
            self._gripper_action_name,
            self._scene_service_name,
            self._set_pose_service_name,
        )
        if any(not endpoint.startswith("/simulation/") for endpoint in endpoint_names):
            raise ValueError("Picking action and service names must stay under /simulation/.")
        translation = list(node.get_parameter("object_T_tool_translation_m").value)
        quaternion = list(node.get_parameter("object_T_tool_quaternion_xyzw").value)
        if len(translation) != 3 or len(quaternion) != 4:
            raise ValueError("The configured object_T_tool transform has invalid dimensions.")
        if not np.isclose(np.linalg.norm(quaternion), 1.0, atol=1e-6):
            raise ValueError("The configured object_T_tool quaternion must be normalized xyzw.")
        self._object_T_tool = self._object_tool_transform(translation, quaternion)
        self._move_client = ActionClient(node, MoveGroup, self._move_action_name)
        self._execute_client = ActionClient(node, ExecuteTrajectory, self._execute_action_name)
        self._gripper_client = ActionClient(node, GripperCommand, self._gripper_action_name)
        self._planning_scene_client = node.create_client(
            ApplyPlanningScene,
            self._scene_service_name,
        )
        self._set_entity_pose_client = node.create_client(
            SetEntityPose,
            self._set_pose_service_name,
        )
        self._tf_buffer = Buffer()
        self._tf_listener = TransformListener(self._tf_buffer, node)

    def observe(
        self,
        target_label: str,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickObservation:
        return self._camera.observe(
            target_label,
            self._calibration,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )

    @staticmethod
    def _object_tool_transform(
        translation: list[float],
        quaternion_xyzw: list[float],
    ) -> RigidTransform:
        x, y, z, w = quaternion_xyzw
        matrix = np.eye(4, dtype=np.float64)
        matrix[:3, :3] = np.array(
            [
                [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
            ],
            dtype=np.float64,
        )
        matrix[:3, 3] = translation
        return RigidTransform(
            parent_frame="object",
            child_frame="panda_hand_tcp",
            matrix=matrix.tolist(),
        )

    @staticmethod
    def _await_future(
        future,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool] | None = None,
        cancel_active: Callable[[], None] | None = None,
    ):
        completed = threading.Event()
        future.add_done_callback(lambda _future: completed.set())
        deadline = time.monotonic() + timeout_seconds
        while not completed.wait(0.05):
            if is_cancelled is not None:
                try:
                    cancelled = is_cancelled()
                except Exception:
                    if cancel_active is not None:
                        cancel_active()
                    raise
                if cancelled:
                    if cancel_active is not None:
                        cancel_active()
                    raise PickWorkflowCancelled()
            if time.monotonic() >= deadline:
                if cancel_active is not None:
                    cancel_active()
                raise PickWorkflowError("timeout", "A ROS simulation action exceeded its deadline.")
        return future.result()

    def _cancel_goal(self, goal_handle) -> None:
        cancel_future = goal_handle.cancel_goal_async()
        self._await_future(cancel_future, timeout_seconds=2.0)
        result_future = goal_handle.get_result_async()
        self._await_future(result_future, timeout_seconds=3.0)

    def _wait_for_action_server(
        self,
        client: ActionClient,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> None:
        deadline = time.monotonic() + timeout_seconds
        while not client.wait_for_server(
            timeout_sec=min(0.1, max(deadline - time.monotonic(), 0.0))
        ):
            if is_cancelled():
                raise PickWorkflowCancelled()
            if time.monotonic() >= deadline:
                raise PickWorkflowError(
                    "simulation_unavailable",
                    "A required MoveIt or gripper action server is unavailable.",
                )

    def prepare_scene(
        self,
        scene_id: str,
        seed: int,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> None:
        if scene_id != "panda_table_pick_v1":
            raise PickWorkflowError("simulation_unavailable", "Unsupported Gazebo scene.")
        self._wait_for_service(
            self._set_entity_pose_client,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        target = seeded_target_pose(seed)
        orientation_x, orientation_y, orientation_z, orientation_w = target.as_xyzw_quaternion()
        request = SetEntityPose.Request()
        request.entity.name = self._entity_name
        request.pose.position.x = target.x_m
        request.pose.position.y = target.y_m
        request.pose.position.z = target.z_m
        request.pose.orientation.x = orientation_x
        request.pose.orientation.y = orientation_y
        request.pose.orientation.z = orientation_z
        request.pose.orientation.w = orientation_w
        response = self._await_future(
            self._set_entity_pose_client.call_async(request),
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        if not response.success:
            raise PickWorkflowError(
                "simulation_unavailable",
                "Gazebo refused to place the seeded picking target.",
            )
        self._reset_target_scene(timeout_seconds, is_cancelled)

    def _wait_for_service(self, client, *, timeout_seconds: float, is_cancelled) -> None:
        deadline = time.monotonic() + timeout_seconds
        while not client.wait_for_service(
            timeout_sec=min(0.1, max(deadline - time.monotonic(), 0.0))
        ):
            if is_cancelled():
                raise PickWorkflowCancelled()
            if time.monotonic() >= deadline:
                raise PickWorkflowError(
                    "simulation_unavailable",
                    "A required Gazebo/MoveIt service is unavailable.",
                )

    def _apply_scene(self, scene: PlanningScene, *, timeout_seconds: float, is_cancelled) -> None:
        self._wait_for_service(
            self._planning_scene_client,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        request = ApplyPlanningScene.Request()
        request.scene = scene
        response = self._await_future(
            self._planning_scene_client.call_async(request),
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        if not response.success:
            raise PickWorkflowError(
                "simulation_unavailable",
                "MoveIt rejected the planning scene update.",
            )

    def _reset_target_scene(self, timeout_seconds: float, is_cancelled) -> None:
        scene = PlanningScene()
        scene.is_diff = True
        attached = AttachedCollisionObject()
        attached.link_name = self._end_effector_link
        attached.object.id = PICK_TARGET_MODEL
        attached.object.operation = CollisionObject.REMOVE
        scene.robot_state.attached_collision_objects = [attached]
        scene.robot_state.is_diff = True
        target = CollisionObject()
        target.id = PICK_TARGET_MODEL
        target.header.frame_id = "world"
        target.operation = CollisionObject.REMOVE
        table = self._table_collision_object()
        scene.world.collision_objects = [table, target]
        self._set_touch_allowances(scene)
        self._apply_scene(scene, timeout_seconds=timeout_seconds, is_cancelled=is_cancelled)

    @staticmethod
    def _set_touch_allowances(scene: PlanningScene) -> None:
        names = [PICK_TARGET_MODEL, *TOUCH_LINKS]
        matrix = scene.allowed_collision_matrix
        matrix.entry_names = names
        matrix.entry_values = []
        for row, _name in enumerate(names):
            entry = AllowedCollisionEntry()
            entry.enabled = [
                row == column or (row == 0 and column > 0) or (column == 0 and row > 0)
                for column in range(len(names))
            ]
            matrix.entry_values.append(entry)

    @staticmethod
    def _table_collision_object() -> CollisionObject:
        table = CollisionObject()
        table.id = TABLE_COLLISION_ID
        table.header.frame_id = "world"
        primitive = SolidPrimitive()
        primitive.type = SolidPrimitive.BOX
        primitive.dimensions = [0.8, 0.8, 0.05]
        pose = PoseStamped().pose
        pose.position.x = 0.45
        pose.position.z = 0.005
        pose.orientation.w = 1.0
        table.primitives = [primitive]
        table.primitive_poses = [pose]
        table.operation = CollisionObject.ADD
        return table

    def _set_target_collision(
        self,
        pose: PoseEstimate,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> None:
        object_matrix = np.asarray(pose.world_T_object.matrix, dtype=np.float64)
        center_offset = np.array([0.04, 0.025, 0.03, 1.0])
        collision_matrix = object_matrix.copy()
        collision_matrix[:3, 3] = (object_matrix @ center_offset)[:3]
        target = CollisionObject()
        target.id = PICK_TARGET_MODEL
        target.header.frame_id = "world"
        primitive = SolidPrimitive()
        primitive.type = SolidPrimitive.BOX
        primitive.dimensions = [0.08, 0.05, 0.06]
        pose_stamped = PoseStamped()
        _matrix_to_pose(collision_matrix, pose_stamped)
        target.primitives = [primitive]
        target.primitive_poses = [pose_stamped.pose]
        target.operation = CollisionObject.ADD
        scene = PlanningScene()
        scene.is_diff = True
        scene.world.collision_objects = [self._table_collision_object(), target]
        self._set_touch_allowances(scene)
        self._apply_scene(scene, timeout_seconds=timeout_seconds, is_cancelled=is_cancelled)

    def _world_tool_goal(self, object_pose: PoseEstimate, *, lift_m: float = 0) -> np.ndarray:
        world_T_object = np.asarray(object_pose.world_T_object.matrix, dtype=np.float64).copy()
        world_T_object[2, 3] += lift_m
        return world_T_object @ np.asarray(self._object_T_tool.matrix, dtype=np.float64)

    def _plan_goal(
        self,
        world_T_tool: np.ndarray,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickPlan:
        self._wait_for_action_server(
            self._move_client,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        goal = MoveGroup.Goal()
        request = goal.request
        request.group_name = self._planning_group
        request.planner_id = self._planner_id
        request.num_planning_attempts = 3
        request.allowed_planning_time = min(timeout_seconds, 3.0)
        request.max_velocity_scaling_factor = 0.15
        request.max_acceleration_scaling_factor = 0.1
        constraints = Constraints()
        target_pose = PoseStamped()
        target_pose.header.frame_id = "world"
        _matrix_to_pose(world_T_tool, target_pose)
        position = PositionConstraint()
        position.header = target_pose.header
        position.link_name = self._end_effector_link
        volume = BoundingVolume()
        primitive = SolidPrimitive()
        primitive.type = SolidPrimitive.SPHERE
        primitive.dimensions = [0.006]
        volume.primitives = [primitive]
        volume.primitive_poses = [target_pose.pose]
        position.constraint_region = volume
        position.weight = 1.0
        orientation = OrientationConstraint()
        orientation.header = target_pose.header
        orientation.link_name = self._end_effector_link
        orientation.orientation = target_pose.pose.orientation
        orientation.absolute_x_axis_tolerance = 0.12
        orientation.absolute_y_axis_tolerance = 0.12
        orientation.absolute_z_axis_tolerance = 0.12
        orientation.weight = 1.0
        constraints.position_constraints = [position]
        constraints.orientation_constraints = [orientation]
        request.goal_constraints = [constraints]
        goal.planning_options.plan_only = True
        sent = self._move_client.send_goal_async(goal)
        handle = self._await_future(
            sent,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        if not handle.accepted:
            return PickPlan(False, self._planner_id, 0.0, None)
        wrapped = self._await_future(
            handle.get_result_async(),
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
            cancel_active=lambda: self._cancel_goal(handle),
        )
        result = wrapped.result
        reachable = (
            wrapped.status == GoalStatus.STATUS_SUCCEEDED
            and result.error_code.val == MoveItErrorCodes.SUCCESS
            and bool(result.planned_trajectory.joint_trajectory.points)
        )
        checksum = (
            hashlib.sha256(serialize_message(result.planned_trajectory)).hexdigest()
            if reachable
            else None
        )
        return PickPlan(
            reachable,
            self._planner_id,
            result.planning_time * 1000,
            checksum,
            result.planned_trajectory if reachable else None,
        )

    def plan(
        self,
        pose: PoseEstimate,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickPlan:
        self._set_target_collision(
            pose,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        return self._plan_goal(
            self._world_tool_goal(pose),
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )

    def _execute_trajectory(
        self,
        trajectory,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> bool:
        self._wait_for_action_server(
            self._execute_client,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        goal = ExecuteTrajectory.Goal()
        goal.trajectory = trajectory
        handle = self._await_future(
            self._execute_client.send_goal_async(goal),
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        if not handle.accepted:
            return False
        wrapped = self._await_future(
            handle.get_result_async(),
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
            cancel_active=lambda: self._cancel_goal(handle),
        )
        return (
            wrapped.status == GoalStatus.STATUS_SUCCEEDED
            and wrapped.result.error_code.val == MoveItErrorCodes.SUCCESS
        )

    def _close_gripper(self, *, timeout_seconds: float, is_cancelled) -> bool:
        self._wait_for_action_server(
            self._gripper_client,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        goal = GripperCommand.Goal()
        goal.command.position = self._gripper_closed_position_m
        goal.command.max_effort = self._gripper_max_effort_n
        handle = self._await_future(
            self._gripper_client.send_goal_async(goal),
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        if not handle.accepted:
            return False
        wrapped = self._await_future(
            handle.get_result_async(),
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
            cancel_active=lambda: self._cancel_goal(handle),
        )
        return wrapped.status == GoalStatus.STATUS_SUCCEEDED and (
            wrapped.result.reached_goal or wrapped.result.stalled
        )

    def _attach_target(self, *, timeout_seconds: float, is_cancelled) -> None:
        attached = AttachedCollisionObject()
        attached.link_name = self._end_effector_link
        attached.object.id = PICK_TARGET_MODEL
        attached.object.operation = CollisionObject.ADD
        attached.touch_links = list(TOUCH_LINKS)
        scene = PlanningScene()
        scene.is_diff = True
        scene.robot_state.is_diff = True
        scene.robot_state.attached_collision_objects = [attached]
        scene.world.collision_objects = [
            CollisionObject(id=PICK_TARGET_MODEL, operation=CollisionObject.REMOVE)
        ]
        self._apply_scene(scene, timeout_seconds=timeout_seconds, is_cancelled=is_cancelled)

    def execute_pick(
        self,
        plan: PickPlan,
        pose: PoseEstimate,
        *,
        lift_distance_m: float,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickExecution:
        started = time.monotonic()
        deadline = started + timeout_seconds

        def remaining() -> float:
            value = deadline - time.monotonic()
            if value <= 0:
                raise PickWorkflowError("timeout", "Simulation execution exceeded its deadline.")
            if is_cancelled():
                raise PickWorkflowCancelled()
            return value

        if not plan.reachable or plan.opaque_trajectory is None:
            return PickExecution("rejected", 0.0, False)
        if not self._execute_trajectory(
            plan.opaque_trajectory,
            timeout_seconds=remaining(),
            is_cancelled=is_cancelled,
        ):
            return PickExecution("aborted", (time.monotonic() - started) * 1000, False)
        if not self._close_gripper(timeout_seconds=remaining(), is_cancelled=is_cancelled):
            return PickExecution("aborted", (time.monotonic() - started) * 1000, False)
        self._attach_target(timeout_seconds=remaining(), is_cancelled=is_cancelled)
        lift_plan = self._plan_goal(
            self._world_tool_goal(pose, lift_m=lift_distance_m),
            timeout_seconds=remaining(),
            is_cancelled=is_cancelled,
        )
        if not lift_plan.reachable or lift_plan.opaque_trajectory is None:
            return PickExecution("aborted", (time.monotonic() - started) * 1000, True)
        if not self._execute_trajectory(
            lift_plan.opaque_trajectory,
            timeout_seconds=remaining(),
            is_cancelled=is_cancelled,
        ):
            return PickExecution("aborted", (time.monotonic() - started) * 1000, True)
        return PickExecution("succeeded", (time.monotonic() - started) * 1000, True)

    def verify_grasp(
        self,
        before: PoseEstimate,
        *,
        timeout_seconds: float,
        is_cancelled: Callable[[], bool],
    ) -> PickVerification:
        observation = self._camera.observe(
            "crystal_asymmetric_pyramid_v1",
            self._calibration,
            timeout_seconds=timeout_seconds,
            is_cancelled=is_cancelled,
        )
        if not observation.visible:
            return PickVerification(False, False, 1.0)
        try:
            after = estimate_benchmark_pose(
                observation.frame,
                benchmark_id="crystal_asymmetric_pyramid_v1",
                keypoints=observation.keypoints,
                now=datetime.now(UTC),
                max_age_seconds=self._policy.max_observation_age_seconds,
            )
        except ValueError:
            return PickVerification(False, False, 1.0)
        try:
            tool_transform = self._tf_buffer.lookup_transform(
                "world",
                self._end_effector_link,
                Time(
                    nanoseconds=int(after.observed_at.timestamp() * 1_000_000_000),
                    clock_type=ClockType.ROS_TIME,
                ),
                timeout=Duration(seconds=0.5),
            )
            validate_transform_timestamp(tool_transform, after.observed_at)
        except Exception as exc:
            raise PickWorkflowError(
                "simulation_unavailable",
                "MoveIt TF did not provide the post-action end-effector pose.",
            ) from exc
        world_T_tool = _transform_matrix(tool_transform)
        world_T_object = np.asarray(after.world_T_object.matrix, dtype=np.float64)
        tool_T_object = np.linalg.inv(world_T_tool) @ world_T_object
        expected_tool_T_object = np.linalg.inv(
            np.asarray(self._object_T_tool.matrix, dtype=np.float64)
        )
        relative_error = float(np.linalg.norm(tool_T_object[:3, 3] - expected_tool_T_object[:3, 3]))
        initial_object = np.asarray(before.world_T_object.matrix, dtype=np.float64)[:3, 3]
        final_object = world_T_object[:3, 3]
        expected_lift = np.array([0.0, 0.0, self._policy.lift_distance_m])
        following_error = float(np.linalg.norm(final_object - initial_object - expected_lift))
        error = max(relative_error, following_error)
        attached = (
            np.linalg.norm(final_object - initial_object) >= self._policy.lift_distance_m * 0.5
            and relative_error <= self._policy.max_grasp_following_error_m
        )
        return PickVerification(
            grasp_verified=bool(attached and error <= self._policy.max_grasp_following_error_m),
            object_attached=bool(attached),
            following_error_m=error,
        )
