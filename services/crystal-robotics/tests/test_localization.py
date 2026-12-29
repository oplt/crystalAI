from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from pydantic import ValidationError

from crystal_robotics.contracts import (
    CalibrationProvenance,
    CameraIntrinsics,
    RigidTransform,
    RoboticsCalibration,
    SimulationRgbdFrame,
    decode_depth_buffer,
    robotics_calibration_checksum,
)
from crystal_robotics.localization import BoundingBoxPx, localize_object
from crystal_robotics.pose import (
    BENCHMARK_ID,
    ModelKeypoint,
    PoseTruth,
    estimate_benchmark_pose,
    evaluate_pose,
)
from crystal_robotics.ros2_adapter import simulation_frame_from_ros
from crystal_robotics.transforms import validate_rigid_transform

NOW = datetime.now(UTC)
INTRINSICS = CameraIntrinsics(
    fx_px=200.0,
    fy_px=200.0,
    cx_px=50.0,
    cy_px=50.0,
    image_width_px=100,
    image_height_px=100,
)
IDENTITY = np.eye(4, dtype=np.float64).tolist()


def _calibration(
    world_T_camera: list[list[float]] | None = None,
) -> RoboticsCalibration:
    transform = RigidTransform(
        parent_frame="world",
        child_frame="camera_optical",
        matrix=world_T_camera or IDENTITY,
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
    return RoboticsCalibration(
        intrinsics=INTRINSICS,
        world_T_camera=transform,
        provenance=provenance,
        pixel_sigma_px=0.5,
        depth_sigma_m=0.01,
    )


def _frame(
    *,
    calibration: RoboticsCalibration | None = None,
    depth: np.ndarray | None = None,
    observed_at: datetime = NOW,
) -> SimulationRgbdFrame:
    return SimulationRgbdFrame(
        frame_id="sim-frame-1",
        observed_at=observed_at,
        rgb8=np.zeros((100, 100, 3), dtype=np.uint8),
        depth_m=depth if depth is not None else np.full((100, 100), 2.0, dtype=np.float32),
        depth_encoding="32FC1_m",
        calibration=calibration or _calibration(),
    )


def test_rgbd_localization_reconstructs_world_point_and_covariance() -> None:
    matrix = np.eye(4)
    matrix[:3, 3] = [1.0, -2.0, 0.5]
    calibration = _calibration(matrix.tolist())
    result = localize_object(
        _frame(calibration=calibration),
        object_label="part",
        bbox=BoundingBoxPx(x1=40, y1=40, x2=60, y2=60),
        now=NOW,
    )
    assert result.point_camera_m == pytest.approx((0.0, 0.0, 2.0))
    assert result.point_world_m == pytest.approx((1.0, -2.0, 2.5))
    assert result.translation_unit == "m"
    assert result.calibration_checksum == "a" * 64
    assert np.asarray(result.covariance_world_m2).shape == (3, 3)


def test_calibration_snapshot_checksum_matches_backend_unicode_serialization() -> None:
    transform = RigidTransform(
        parent_frame="world",
        child_frame="camera_optical",
        matrix=IDENTITY,
    )
    provenance = CalibrationProvenance(
        calibration_id="calibration-é",
        calibration_checksum="a" * 64,
        snapshot_checksum="0" * 64,
        status="approved",
        station_id="station-é",
        camera_id="camera-é",
        approved_at=NOW - timedelta(minutes=1),
    )
    content = {
        "intrinsics": INTRINSICS.model_dump(mode="json"),
        "world_T_camera": transform.model_dump(mode="json"),
        "pixel_sigma_px": 0.5,
        "depth_sigma_m": 0.01,
        "calibration_id": provenance.calibration_id,
        "calibration_checksum": provenance.calibration_checksum,
        "station_id": provenance.station_id,
        "camera_id": provenance.camera_id,
    }
    encoded = json.dumps(
        content,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    provenance.snapshot_checksum = hashlib.sha256(encoded).hexdigest()
    RoboticsCalibration(
        intrinsics=INTRINSICS,
        world_T_camera=transform,
        provenance=provenance,
        pixel_sigma_px=0.5,
        depth_sigma_m=0.01,
    )


def test_rejects_wrong_units_frame_direction_reflection_and_stale_depth() -> None:
    with pytest.raises(ValidationError, match="translation_unit"):
        RigidTransform(
            parent_frame="world",
            child_frame="camera_optical",
            translation_unit="mm",
            matrix=IDENTITY,
        )
    with pytest.raises(ValidationError, match="right-handed"):
        RigidTransform(
            parent_frame="world",
            child_frame="camera_optical",
            matrix=np.diag([-1.0, 1.0, 1.0, 1.0]).tolist(),
        )
    with pytest.raises(ValidationError, match="world_T_camera"):
        RoboticsCalibration(
            intrinsics=INTRINSICS,
            world_T_camera=RigidTransform(
                parent_frame="camera_optical",
                child_frame="world",
                matrix=IDENTITY,
            ),
            provenance=CalibrationProvenance(
                calibration_id="calibration-1",
                calibration_checksum="a" * 64,
                snapshot_checksum="0" * 64,
                status="approved",
                station_id="station-1",
                camera_id="camera-1",
                approved_at=NOW - timedelta(minutes=1),
            ),
            pixel_sigma_px=0.5,
            depth_sigma_m=0.01,
        )
    with pytest.raises(ValueError, match="stale"):
        localize_object(
            _frame(observed_at=NOW - timedelta(seconds=3)),
            object_label="part",
            bbox=BoundingBoxPx(x1=40, y1=40, x2=60, y2=60),
            now=NOW,
        )


def test_missing_depth_and_unapproved_or_tampered_calibration_are_rejected() -> None:
    depth = np.zeros((100, 100), dtype=np.float32)
    with pytest.raises(ValueError, match="missing sufficient valid depth"):
        localize_object(
            _frame(depth=depth),
            object_label="part",
            bbox=BoundingBoxPx(x1=40, y1=40, x2=60, y2=60),
            now=NOW,
        )
    calibration = _calibration().model_copy(deep=True)
    calibration.provenance.snapshot_checksum = "f" * 64
    with pytest.raises(ValidationError, match="snapshot checksum"):
        SimulationRgbdFrame(
            frame_id="sim-frame-1",
            observed_at=NOW,
            rgb8=np.zeros((100, 100, 3), dtype=np.uint8),
            depth_m=np.ones((100, 100), dtype=np.float32),
            depth_encoding="32FC1_m",
            calibration=calibration,
        )
    with pytest.raises(ValidationError, match="status"):
        CalibrationProvenance(
            calibration_id="calibration-1",
            calibration_checksum="a" * 64,
            snapshot_checksum="b" * 64,
            status="uploaded",
            station_id="station-1",
            camera_id="camera-1",
            approved_at=NOW - timedelta(minutes=1),
        )


def test_depth_units_are_explicit_and_pose_benchmark_matches_known_truth() -> None:
    depth = decode_depth_buffer(np.array([[1500]], dtype=np.uint16), encoding="16UC1")
    assert depth[0, 0] == pytest.approx(1.5)
    with pytest.raises(ValueError, match="Unsupported"):
        decode_depth_buffer(np.array([[1]], dtype=np.uint16), encoding="millimeters")

    from crystal_robotics.pose import POSE_BENCHMARKS

    object_points = POSE_BENCHMARKS[BENCHMARK_ID]
    rotation_vector = np.array([0.15, -0.1, 0.2], dtype=np.float64)
    translation_vector = np.array([[0.02], [-0.01], [1.2]], dtype=np.float64)
    camera_matrix = np.array([[200.0, 0, 50.0], [0, 200.0, 50.0], [0, 0, 1.0]])
    image_points, _ = cv2.projectPoints(
        object_points, rotation_vector, translation_vector, camera_matrix, None
    )
    keypoints = [
        ModelKeypoint(index=index, u_px=float(point[0]), v_px=float(point[1]))
        for index, point in enumerate(image_points.reshape(-1, 2))
    ]
    frame = _frame()
    estimate = estimate_benchmark_pose(
        frame,
        benchmark_id=BENCHMARK_ID,
        keypoints=keypoints,
        now=NOW,
    )
    rotation, _ = cv2.Rodrigues(rotation_vector)
    truth_matrix = np.eye(4)
    truth_matrix[:3, :3] = rotation
    truth_matrix[:3, 3] = translation_vector.reshape(3)
    truth = PoseTruth(
        world_T_object=RigidTransform(
            parent_frame="world",
            child_frame="object",
            matrix=truth_matrix.tolist(),
        )
    )
    error = evaluate_pose(estimate, truth)
    assert error.translation_error_m < 1e-5
    assert error.rotation_error_deg < 1e-3
    assert error.reprojection_rmse_px < 1e-4


def test_pose_requires_model_keypoints_not_a_detection_box() -> None:
    with pytest.raises(ValueError, match="every defined model keypoint"):
        estimate_benchmark_pose(
            _frame(),
            benchmark_id=BENCHMARK_ID,
            keypoints=[ModelKeypoint(index=0, u_px=50, v_px=50)] * 4,
            now=NOW,
        )


def test_ros_rgbd_adapter_keeps_timestamp_frames_and_explicit_depth_units() -> None:
    calibration = _calibration()
    seconds = int(NOW.timestamp())
    nanoseconds = int((NOW.timestamp() - seconds) * 1_000_000_000)
    header = SimpleNamespace(
        stamp=SimpleNamespace(sec=seconds, nanosec=nanoseconds),
        frame_id="camera_optical",
    )
    rgb = np.zeros((100, 100, 3), dtype=np.uint8)
    depth = np.full((100, 100), 1500, dtype=np.uint16)
    rgb_message = SimpleNamespace(
        header=header,
        encoding="rgb8",
        width=100,
        height=100,
        step=300,
        data=rgb.tobytes(),
    )
    depth_message = SimpleNamespace(
        header=header,
        encoding="16UC1",
        width=100,
        height=100,
        step=200,
        is_bigendian=False,
        data=depth.tobytes(),
    )
    camera_info = SimpleNamespace(
        header=header,
        width=100,
        height=100,
        k=[200.0, 0, 50.0, 0, 200.0, 50.0, 0, 0, 1],
        d=[],
    )
    frame = simulation_frame_from_ros(
        rgb_message,
        depth_message,
        camera_info,
        calibration=calibration,
        frame_id="simulation-frame",
    )
    assert abs((frame.observed_at - NOW).total_seconds()) < 2e-6
    assert frame.depth_encoding == "16UC1_mm"
    assert frame.depth_m[50, 50] == pytest.approx(1.5)


def test_rigid_transform_validator_rejects_invalid_homogeneous_rotations() -> None:
    with pytest.raises(ValueError, match="finite 4x4"):
        validate_rigid_transform(np.eye(3))
    non_finite = np.eye(4)
    non_finite[0, 3] = np.nan
    with pytest.raises(ValueError, match="finite 4x4"):
        validate_rigid_transform(non_finite)
    bad_bottom_row = np.eye(4)
    bad_bottom_row[3, 0] = 0.1
    with pytest.raises(ValueError, match="homogeneous bottom row"):
        validate_rigid_transform(bad_bottom_row)
    scaled_rotation = np.diag([2.0, 2.0, 2.0, 1.0])
    with pytest.raises(ValueError, match="orthonormal"):
        validate_rigid_transform(scaled_rotation)
    reflection = np.diag([-1.0, 1.0, 1.0, 1.0])
    with pytest.raises(ValueError, match="right-handed"):
        validate_rigid_transform(reflection)


def test_localization_reconstructs_world_point_with_rotated_extrinsic() -> None:
    matrix = np.array(
        [
            [1.0, 0.0, 0.0, 0.5],
            [0.0, 0.0, -1.0, 0.25],
            [0.0, 1.0, 0.0, 0.75],
            [0.0, 0.0, 0.0, 1.0],
        ]
    )
    result = localize_object(
        _frame(calibration=_calibration(matrix.tolist())),
        object_label="part",
        bbox=BoundingBoxPx(x1=40, y1=40, x2=60, y2=60),
        now=NOW,
    )
    assert result.point_camera_m == pytest.approx((0.0, 0.0, 2.0))
    assert result.point_world_m == pytest.approx((0.5, -1.75, 0.75))


def test_box_localization_has_unknown_orientation_and_robust_depth():
    depth = np.full((100, 100), 2.0, dtype=np.float32)
    depth[50, 50] = 100.0
    estimate = localize_object(
        _frame(depth=depth),
        object_label="part",
        bbox=BoundingBoxPx(x1=40, y1=40, x2=60, y2=60),
        now=NOW,
    )
    assert estimate.depth_sample_m == 2.0
    assert estimate.frame_id == "sim-frame-1"
    assert estimate.orientation_status == "unavailable_from_box"
    assert estimate.quaternion_xyzw is None


def test_dynamic_transform_requires_sensor_matched_timestamp():
    from crystal_robotics.ros2_adapter import validate_transform_timestamp

    stamp = SimpleNamespace(sec=int(NOW.timestamp()) - 10, nanosec=0)
    with pytest.raises(ValueError, match="synchronized"):
        validate_transform_timestamp(SimpleNamespace(header=SimpleNamespace(stamp=stamp)), NOW)


def test_degenerate_keypoints_do_not_produce_an_observed_orientation():
    with pytest.raises(ValueError, match="degenerate"):
        estimate_benchmark_pose(
            _frame(),
            benchmark_id=BENCHMARK_ID,
            keypoints=[ModelKeypoint(index=index, u_px=50, v_px=50) for index in range(6)],
            now=NOW,
        )


def test_depth_decoder_honors_big_endian_padded_rows():
    from crystal_robotics.ros2_adapter import _decode_depth

    row1 = np.array([1000, 0], dtype=">u2").tobytes() + b"\x00\x00"
    row2 = np.array([1500, 2000], dtype=">u2").tobytes() + b"\x00\x00"
    message = SimpleNamespace(
        encoding="16UC1", width=2, height=2, step=6, is_bigendian=True, data=row1 + row2
    )
    depth, encoding = _decode_depth(message)
    assert encoding == "16UC1"
    np.testing.assert_allclose(depth, [[1.0, 0.0], [1.5, 2.0]])
    message.step = 3
    with pytest.raises(ValueError, match="stride"):
        _decode_depth(message)


def test_detection_from_another_camera_is_rejected():
    from crystal_robotics.ros2_adapter import validate_detection_context

    with pytest.raises(ValueError, match="Detection frame"):
        validate_detection_context(
            SimpleNamespace(header=SimpleNamespace(frame_id="other")), _frame()
        )


def test_nonrectified_images_cannot_use_pinhole_box_localization():
    calibration = _calibration()
    calibration.intrinsics = calibration.intrinsics.model_copy(
        update={"distortion_coefficients": [0.1]}
    )
    calibration.provenance.snapshot_checksum = robotics_calibration_checksum(
        intrinsics=calibration.intrinsics,
        world_T_camera=calibration.world_T_camera,
        pixel_sigma_px=calibration.pixel_sigma_px,
        depth_sigma_m=calibration.depth_sigma_m,
        provenance=calibration.provenance,
    )
    with pytest.raises(ValueError, match="rectified"):
        localize_object(
            _frame(calibration=calibration),
            object_label="part",
            bbox=BoundingBoxPx(x1=40, y1=40, x2=60, y2=60),
            now=NOW,
        )
