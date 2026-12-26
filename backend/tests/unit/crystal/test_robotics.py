from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from backend.modules.crystal.robotics import service
from backend.modules.crystal.robotics.schemas import (
    PICK_SCENE_ID,
    POSE_BENCHMARK_ID,
    RoboticsConfigurationCreate,
    RoboticsJobCreate,
    RoboticsLocalizationResult,
    RoboticsPickEvidence,
    RoboticsPoseBenchmarkResult,
)
from backend.modules.crystal.robotics.service import (
    _validate_job_freshness,
    _validate_submitted_result,
)
from fastapi import HTTPException
from pydantic import ValidationError

NOW = datetime.now(UTC)
IDENTITY = [
    [1.0, 0.0, 0.0, 0.0],
    [0.0, 1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0, 0.0],
    [0.0, 0.0, 0.0, 1.0],
]
CALIBRATION_ID = "calibration-1"
CALIBRATION_CHECKSUM = "a" * 64
SNAPSHOT_CHECKSUM = "b" * 64


def _configuration_payload(**updates):
    payload = {
        "name": "sim-camera",
        "station_id": "station-1",
        "camera_id": "camera-1",
        "calibration_version_id": CALIBRATION_ID,
        "world_T_camera": {
            "parent_frame": "world",
            "child_frame": "camera_optical",
            "translation_unit": "m",
            "matrix": IDENTITY,
        },
        "pixel_sigma_px": 0.5,
        "depth_sigma_m": 0.01,
    }
    payload.update(updates)
    return payload


def _localization_job_payload(**updates):
    payload = {
        "configuration_id": "configuration-1",
        "task": "object_localization",
        "simulation_frame_id": "frame-1",
        "observed_at": NOW,
        "image_width_px": 640,
        "image_height_px": 480,
        "rgb_sha256": "c" * 64,
        "depth_sha256": "d" * 64,
        "depth_encoding": "32FC1_m",
        "bbox_xyxy_px": (10, 10, 30, 30),
        "object_label": "part",
    }
    payload.update(updates)
    return payload


def _configuration_entity():
    return SimpleNamespace(
        calibration_version_id=CALIBRATION_ID,
        calibration_checksum=CALIBRATION_CHECKSUM,
        calibration_snapshot_checksum=SNAPSHOT_CHECKSUM,
        configuration_json={
            "world_T_camera": {"matrix": IDENTITY},
        },
    )


def test_configuration_rejects_units_and_transform_direction() -> None:
    with pytest.raises(ValidationError, match="translation_unit"):
        RoboticsConfigurationCreate.model_validate(
            _configuration_payload(
                world_T_camera={
                    "parent_frame": "world",
                    "child_frame": "camera_optical",
                    "translation_unit": "mm",
                    "matrix": IDENTITY,
                }
            )
        )
    with pytest.raises(ValidationError, match="Extrinsic must be world_T_camera_optical"):
        RoboticsConfigurationCreate.model_validate(
            _configuration_payload(
                world_T_camera={
                    "parent_frame": "camera_optical",
                    "child_frame": "world",
                    "translation_unit": "m",
                    "matrix": IDENTITY,
                }
            )
        )


def test_job_requires_fresh_timestamp_and_exact_task_evidence() -> None:
    localization = RoboticsJobCreate.model_validate(_localization_job_payload())
    _validate_job_freshness(localization, maximum_age_seconds=2, now=NOW)
    with pytest.raises(HTTPException, match="stale"):
        _validate_job_freshness(
            localization,
            maximum_age_seconds=2,
            now=NOW + timedelta(seconds=3),
        )
    with pytest.raises(ValidationError, match="six keypoints"):
        RoboticsJobCreate.model_validate(
            _localization_job_payload(
                task="pose_benchmark",
                bbox_xyxy_px=None,
                object_label=None,
                benchmark_id=POSE_BENCHMARK_ID,
                keypoints=[],
            )
        )


def test_simulation_pick_job_is_scene_bound_and_rejects_client_image_evidence() -> None:
    request = RoboticsJobCreate.model_validate(
        {
            "configuration_id": "configuration-1",
            "task": "simulation_pick",
            "simulation_frame_id": "pick-session-1",
            "object_label": POSE_BENCHMARK_ID,
            "simulation_scene_id": PICK_SCENE_ID,
            "simulation_seed": 42,
            "timeout_seconds": 60,
        }
    )
    assert request.observed_at is None
    assert request.simulation_seed == 42

    invalid = request.model_dump()
    invalid["image_width_px"] = 640
    with pytest.raises(ValidationError, match="no client-supplied image"):
        RoboticsJobCreate.model_validate(invalid)

    invalid = request.model_dump()
    invalid["simulation_scene_id"] = "unsupported_scene"
    with pytest.raises(ValidationError, match="panda_table_pick_v1"):
        RoboticsJobCreate.model_validate(invalid)


def test_pick_success_evidence_requires_measured_verification() -> None:
    with pytest.raises(ValidationError, match="verified grasp"):
        RoboticsPickEvidence.model_validate(
            {
                "stage": "succeeded",
                "occurred_at": NOW,
                "summary": "Unverified success",
                "grasp_verified": False,
                "object_attached": False,
                "scene_id": PICK_SCENE_ID,
                "seed": 1,
                "duration_ms": 100,
            }
        )


@pytest.mark.asyncio
async def test_simulation_pick_claim_is_exclusive_and_persisted() -> None:
    job = SimpleNamespace(id="job-1", task="simulation_pick", status="queued")
    db = SimpleNamespace(commit=AsyncMock())
    response = SimpleNamespace(status="claimed")
    with (
        patch.object(service, "authorize_crystal_operator", new_callable=AsyncMock),
        patch.object(
            service.repository,
            "get_job",
            new_callable=AsyncMock,
            return_value=job,
        ) as get_job,
        patch.object(service, "_job_response", return_value=response),
    ):
        claimed = await service.claim_job(db, user_id="user-1", job_id=job.id)
        assert claimed.status == "claimed"
        assert job.status == "claimed"
        db.commit.assert_awaited_once()
        get_job.assert_awaited_once_with(db, job.id, for_update=True)

        with pytest.raises(HTTPException, match="no longer queued"):
            await service.claim_job(db, user_id="user-1", job_id=job.id)
        db.commit.assert_awaited_once()


def test_backend_verifies_localization_transform_and_pose_composition() -> None:
    localization_job = SimpleNamespace(
        task="object_localization",
        observed_at=NOW,
        input_json=_localization_job_payload(),
    )
    config = _configuration_entity()
    good_localization = RoboticsLocalizationResult.model_validate(
        {
            "result_type": "object_localization",
            "observed_at": NOW,
            "object_label": "part",
            "world_frame": "world",
            "camera_frame": "camera_optical",
            "transform_direction": "world_T_camera",
            "translation_unit": "m",
            "point_camera_m": [0, 0, 2],
            "point_world_m": [0, 0, 2],
            "covariance_world_m2": [[0.01, 0, 0], [0, 0.01, 0], [0, 0, 0.01]],
            "depth_sample_m": 2,
            "calibration_version_id": CALIBRATION_ID,
            "calibration_checksum": CALIBRATION_CHECKSUM,
            "calibration_snapshot_checksum": SNAPSHOT_CHECKSUM,
        }
    )
    _validate_submitted_result(good_localization, job=localization_job, configuration=config)
    inconsistent = good_localization.model_copy(update={"point_world_m": (0, 0, 3)})
    with pytest.raises(HTTPException, match="inconsistent"):
        _validate_submitted_result(inconsistent, job=localization_job, configuration=config)

    pose_job = SimpleNamespace(
        task="pose_benchmark",
        observed_at=NOW,
        input_json={
            "benchmark_id": POSE_BENCHMARK_ID,
            "task": "pose_benchmark",
            "configuration_id": "configuration-1",
            "simulation_frame_id": "frame-1",
            "observed_at": NOW.isoformat(),
            "image_width_px": 640,
            "image_height_px": 480,
            "rgb_sha256": "c" * 64,
            "depth_sha256": "d" * 64,
            "depth_encoding": "32FC1_m",
            "keypoints": [
                {"index": index, "u_px": 10 + index, "v_px": 20 + index} for index in range(6)
            ],
        },
    )
    pose_result = RoboticsPoseBenchmarkResult.model_validate(
        {
            "result_type": "pose_benchmark",
            "observed_at": NOW,
            "benchmark_id": POSE_BENCHMARK_ID,
            "object_model_id": POSE_BENCHMARK_ID,
            "camera_T_object": {
                "parent_frame": "camera_optical",
                "child_frame": "object",
                "translation_unit": "m",
                "matrix": IDENTITY,
            },
            "world_T_object": {
                "parent_frame": "world",
                "child_frame": "object",
                "translation_unit": "m",
                "matrix": IDENTITY,
            },
            "quaternion_xyzw": [0, 0, 0, 1],
            "quaternion_order": "xyzw",
            "covariance_order": "rotation_xyz_rad_then_translation_xyz_m",
            "pose_covariance_camera": [
                [0.01 if row == column else 0 for column in range(6)] for row in range(6)
            ],
            "reprojection_rmse_px": 0,
            "calibration_version_id": CALIBRATION_ID,
            "calibration_checksum": CALIBRATION_CHECKSUM,
            "calibration_snapshot_checksum": SNAPSHOT_CHECKSUM,
        }
    )
    _validate_submitted_result(pose_result, job=pose_job, configuration=config)
    wrong_direction = pose_result.world_T_object.model_copy(
        update={
            "matrix": [
                [1.0, 0, 0, -1],
                [0, 1.0, 0, 0],
                [0, 0, 1.0, 0],
                [0, 0, 0, 1.0],
            ]
        }
    )
    with pytest.raises(HTTPException, match="world_T_camera multiplied"):
        _validate_submitted_result(
            pose_result.model_copy(update={"world_T_object": wrong_direction}),
            job=pose_job,
            configuration=config,
        )
