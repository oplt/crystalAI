"""Lazy ROS 2 message adapters; importing the core package never imports ROS."""

from __future__ import annotations

import math
from datetime import UTC, datetime

import numpy as np

from crystal_robotics.contracts import (
    RoboticsCalibration,
    SimulationRgbdFrame,
    decode_depth_buffer,
)


def _message_timestamp(message: object) -> datetime:
    stamp = getattr(getattr(message, "header", None), "stamp", None)
    if stamp is None:
        raise ValueError("ROS sensor message is missing its acquisition timestamp.")
    seconds = int(getattr(stamp, "sec", -1))
    nanoseconds = int(getattr(stamp, "nanosec", -1))
    if seconds < 0 or not 0 <= nanoseconds < 1_000_000_000:
        raise ValueError("ROS sensor timestamp is invalid.")
    return datetime.fromtimestamp(seconds + nanoseconds / 1_000_000_000, UTC)


def _decode_rgb8(message: object) -> np.ndarray:
    encoding = getattr(message, "encoding", None)
    if encoding != "rgb8":
        raise ValueError("Simulation RGB input must use the explicit rgb8 encoding.")
    width = int(getattr(message, "width", -1))
    height = int(getattr(message, "height", -1))
    step = int(getattr(message, "step", -1))
    data = memoryview(getattr(message, "data", b""))
    row_bytes = width * 3
    if width <= 0 or height <= 0 or step < row_bytes or data.nbytes < step * height:
        raise ValueError("ROS RGB buffer size or stride does not match its image dimensions.")
    rows = np.frombuffer(data, dtype=np.uint8, count=step * height).reshape(height, step)
    return rows[:, :row_bytes].reshape(height, width, 3).copy()


def _decode_depth(message: object) -> tuple[np.ndarray, str]:
    encoding = getattr(message, "encoding", None)
    width = int(getattr(message, "width", -1))
    height = int(getattr(message, "height", -1))
    step = int(getattr(message, "step", -1))
    data = memoryview(getattr(message, "data", b""))
    is_bigendian = bool(getattr(message, "is_bigendian", False))
    if encoding == "32FC1":
        item_size = 4
        dtype = np.dtype(">f4" if is_bigendian else "<f4")
    elif encoding == "16UC1":
        item_size = 2
        dtype = np.dtype(">u2" if is_bigendian else "<u2")
    else:
        raise ValueError(f"Unsupported ROS depth encoding: {encoding}")
    row_bytes = width * item_size
    if width <= 0 or height <= 0 or step < row_bytes or data.nbytes < step * height:
        raise ValueError("ROS depth buffer size or stride does not match its image dimensions.")
    rows = np.frombuffer(data, dtype=np.uint8, count=step * height).reshape(height, step)
    pixels = np.ascontiguousarray(rows[:, :row_bytes])
    raw_depth = pixels.view(dtype).reshape(height, width)
    return decode_depth_buffer(raw_depth, encoding=encoding), encoding


def simulation_frame_from_ros(
    rgb_message: object,
    depth_message: object,
    camera_info: object,
    *,
    calibration: RoboticsCalibration,
    frame_id: str,
    maximum_sync_delta_seconds: float = 0.05,
) -> SimulationRgbdFrame:
    """Decode synchronized ROS Image/CameraInfo messages into a simulation frame."""

    if not math.isfinite(maximum_sync_delta_seconds) or not 0 <= maximum_sync_delta_seconds <= 1:
        raise ValueError(
            "Sensor synchronization tolerance must be finite and between 0 and 1 seconds."
        )
    rgb_time = _message_timestamp(rgb_message)
    depth_time = _message_timestamp(depth_message)
    info_time = _message_timestamp(camera_info)
    timestamps = (rgb_time, depth_time, info_time)
    if (
        max(stamp.timestamp() for stamp in timestamps)
        - min(stamp.timestamp() for stamp in timestamps)
        > maximum_sync_delta_seconds
    ):
        raise ValueError("RGB, depth, and CameraInfo observations are not synchronized.")
    rgb_frame_id = getattr(getattr(rgb_message, "header", None), "frame_id", "")
    depth_frame_id = getattr(getattr(depth_message, "header", None), "frame_id", "")
    info_frame_id = getattr(getattr(camera_info, "header", None), "frame_id", "")
    expected_frame = calibration.world_T_camera.child_frame
    if {rgb_frame_id, depth_frame_id, info_frame_id} != {expected_frame}:
        raise ValueError("ROS sensor frame IDs do not match the calibrated camera optical frame.")

    intrinsics = calibration.intrinsics
    width = int(getattr(camera_info, "width", -1))
    height = int(getattr(camera_info, "height", -1))
    matrix = list(getattr(camera_info, "k", []))
    if width != intrinsics.image_width_px or height != intrinsics.image_height_px:
        raise ValueError("CameraInfo image size does not match the approved calibration.")
    if len(matrix) != 9 or not np.allclose(
        np.asarray(matrix, dtype=np.float64).reshape(3, 3),
        [
            [intrinsics.fx_px, 0.0, intrinsics.cx_px],
            [0.0, intrinsics.fy_px, intrinsics.cy_px],
            [0.0, 0.0, 1.0],
        ],
        atol=1e-6,
    ):
        raise ValueError("CameraInfo intrinsics do not match the approved calibration.")

    rgb8 = _decode_rgb8(rgb_message)
    depth_m, depth_encoding = _decode_depth(depth_message)
    actual_distortion = list(getattr(camera_info, "d", []))
    expected_distortion = list(intrinsics.distortion_coefficients)
    if not expected_distortion:
        expected_distortion = [0.0] * len(actual_distortion)
    if len(actual_distortion) != len(expected_distortion) or not np.allclose(
        actual_distortion, expected_distortion, atol=1e-6
    ):
        raise ValueError("CameraInfo distortion does not match the approved calibration.")
    if rgb_time != depth_time or rgb_time != info_time:
        # Exact stamps are preferred; bounded synchronization above permits transport jitter.
        # Use the oldest contributing observation so freshness cannot hide stale depth.
        observed_at = min(timestamps)
    else:
        observed_at = rgb_time
    return SimulationRgbdFrame(
        frame_id=frame_id,
        observed_at=observed_at,
        rgb8=rgb8,
        depth_m=depth_m,
        depth_encoding="32FC1_m" if depth_encoding == "32FC1" else "16UC1_mm",
        calibration=calibration,
    )


def validate_transform_timestamp(
    message: object, observed_at: datetime, *, tolerance_seconds: float = 0.05
) -> None:
    """Reject stale dynamic TF instead of mixing the latest robot pose with an old image."""
    if not math.isfinite(tolerance_seconds) or not 0 <= tolerance_seconds <= 1:
        raise ValueError("Transform synchronization tolerance is invalid.")
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("Transform reference time must include a timezone.")
    if abs((_message_timestamp(message) - observed_at).total_seconds()) > tolerance_seconds:
        raise ValueError("Transform is not synchronized with the RGB-D observation.")


def validate_detection_context(message: object, frame: SimulationRgbdFrame) -> None:
    header = getattr(message, "header", None)
    if getattr(header, "frame_id", None) != frame.calibration.world_T_camera.child_frame:
        raise ValueError("Detection frame does not match the RGB-D camera.")
    validate_transform_timestamp(message, frame.observed_at)
