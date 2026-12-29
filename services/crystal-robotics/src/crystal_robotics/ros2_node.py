"""ROS 2 node for simulation-only RGB-D object localization.

ROS modules live exclusively in this package. The node publishes positions to
the simulation namespace and has no robot-command publishers or action clients.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import rclpy
from geometry_msgs.msg import PointStamped
from message_filters import ApproximateTimeSynchronizer, Subscriber
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CameraInfo, Image
from vision_msgs.msg import Detection2DArray

from crystal_robotics.contracts import RoboticsCalibration
from crystal_robotics.localization import BoundingBoxPx, localize_object
from crystal_robotics.ros2_adapter import simulation_frame_from_ros, validate_detection_context


class SimulationRgbdLocalizer(Node):
    """Lift detector boxes to world-frame points from simulation RGB-D input."""

    def __init__(self) -> None:
        super().__init__("crystal_robotics_localizer")
        self.declare_parameter("calibration_json", "")
        calibration_json = str(self.get_parameter("calibration_json").value)
        if not calibration_json:
            raise ValueError("calibration_json must contain an approved robotics snapshot.")
        self.calibration = RoboticsCalibration.model_validate(json.loads(calibration_json))

        self.declare_parameter("rgb_topic", "/simulation/camera/rgb")
        self.declare_parameter("depth_topic", "/simulation/camera/depth")
        self.declare_parameter("camera_info_topic", "/simulation/camera/camera_info")
        self.declare_parameter("detections_topic", "/simulation/camera/detections")
        self.declare_parameter("output_topic", "/simulation/crystal/localized_points")
        topics = [
            str(self.get_parameter(name).value)
            for name in (
                "rgb_topic",
                "depth_topic",
                "camera_info_topic",
                "detections_topic",
                "output_topic",
            )
        ]
        if any(not topic.startswith("/simulation/") for topic in topics):
            raise ValueError("Simulation localizer topics must stay under /simulation/.")
        rgb_topic, depth_topic, info_topic, detections_topic, output_topic = topics

        self.publisher = self.create_publisher(PointStamped, output_topic, 10)
        subscribers = [
            Subscriber(self, Image, rgb_topic, qos_profile=qos_profile_sensor_data),
            Subscriber(self, Image, depth_topic, qos_profile=qos_profile_sensor_data),
            Subscriber(self, CameraInfo, info_topic, qos_profile=qos_profile_sensor_data),
            Subscriber(
                self, Detection2DArray, detections_topic, qos_profile=qos_profile_sensor_data
            ),
        ]
        self.synchronizer = ApproximateTimeSynchronizer(
            subscribers,
            queue_size=10,
            slop=0.05,
            allow_headerless=False,
        )
        self.synchronizer.registerCallback(self._on_observation)

    def _on_observation(
        self,
        rgb_message: Image,
        depth_message: Image,
        camera_info: CameraInfo,
        detections: Detection2DArray,
    ) -> None:
        try:
            frame = simulation_frame_from_ros(
                rgb_message,
                depth_message,
                camera_info,
                calibration=self.calibration,
                frame_id=f"{self.calibration.provenance.camera_id}:{rgb_message.header.stamp.sec}:"
                f"{rgb_message.header.stamp.nanosec}",
            )
            validate_detection_context(detections, frame)
            frame.validate_freshness(now=datetime.now(UTC), max_age_seconds=2.0)
            for detection in detections.detections:
                if not detection.results:
                    continue
                center = detection.bbox.center.position
                half_width = detection.bbox.size_x / 2.0
                half_height = detection.bbox.size_y / 2.0
                hypothesis = detection.results[0].hypothesis
                estimate = localize_object(
                    frame,
                    object_label=hypothesis.class_id or "unclassified",
                    bbox=BoundingBoxPx(
                        x1=center.x - half_width,
                        y1=center.y - half_height,
                        x2=center.x + half_width,
                        y2=center.y + half_height,
                    ),
                    now=datetime.now(UTC),
                )
                message = PointStamped()
                message.header.stamp = rgb_message.header.stamp
                message.header.frame_id = estimate.world_frame
                message.point.x, message.point.y, message.point.z = estimate.point_world_m
                self.publisher.publish(message)
        except (TypeError, ValueError) as exc:
            self.get_logger().warning(f"Rejected simulation RGB-D observation: {exc}")


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=args)
    node = SimulationRgbdLocalizer()
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.shutdown()
