from datetime import UTC, datetime, timedelta

import pytest
from backend.modules.crystal.calibration.models import CalibrationStatus, CrystalCalibration
from backend.modules.crystal.calibration.schemas import calibration_checksum
from backend.modules.crystal.robotics import service
from backend.modules.crystal.robotics.schemas import (
    RoboticsConfigurationCreate,
    RoboticsJobCreate,
    RoboticsJobResultSubmit,
    RoboticsJobTransition,
    RoboticsLocalizationResult,
    RoboticsPickEvidence,
    RoboticsSimulationPickResult,
    RoboticsTransform,
)
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_robotics_configuration_job_and_result_persist(camera_database) -> None:
    now = datetime.now(UTC)
    geometry = {
        "focal_length_mm": 12.0,
        "pixel_size_mm": 0.003,
        "working_distance_mm": 500.0,
        "principal_point_px": [320.0, 240.0],
        "distortion_coefficients": [],
        "image_width_px": 640,
        "image_height_px": 480,
    }
    uncertainty = {
        "scale_factor": 0.01,
        "translation_mm": 0.2,
        "angular_deg": 0.1,
        "coverage_probability": 0.95,
    }
    checksum = calibration_checksum(
        {
            "version": "v1",
            "station_id": "station",
            "camera_id": "camera",
            "lens_id": "lens-1",
            "geometry": geometry,
            "uncertainty": uncertainty,
            "notes": None,
        }
    )
    async with camera_database() as db:
        db.add(
            CrystalCalibration(
                id="robotics-calibration",
                station_id="station",
                camera_id="camera",
                lens_id="lens-1",
                version="v1",
                geometry_json=geometry,
                uncertainty_json=uncertainty,
                status=CalibrationStatus.APPROVED.value,
                checksum=checksum,
                created_by_id="user",
                approved_by_id="user",
                approved_at=now,
            )
        )
        await db.commit()

    async with camera_database() as db:
        configuration = await service.create_configuration(
            db,
            user_id="user",
            payload=RoboticsConfigurationCreate(
                name="sim-camera",
                station_id="station",
                camera_id="camera",
                calibration_version_id="robotics-calibration",
                world_T_camera=RoboticsTransform(
                    parent_frame="world",
                    child_frame="camera_optical",
                    translation_unit="m",
                    matrix=[
                        [1, 0, 0, 1],
                        [0, 1, 0, 2],
                        [0, 0, 1, 3],
                        [0, 0, 0, 1],
                    ],
                ),
                pixel_sigma_px=0.5,
                depth_sigma_m=0.01,
            ),
        )
        assert configuration.intrinsics.fx_px == pytest.approx(4000)
        assert configuration.calibration_checksum == checksum
        assert configuration.calibration_snapshot.provenance.calibration_id == (
            configuration.calibration_version_id
        )
        assert configuration.calibration_snapshot.provenance.status == "approved"

        job = await service.create_job(
            db,
            user_id="user",
            payload=RoboticsJobCreate(
                configuration_id=configuration.id,
                task="object_localization",
                simulation_frame_id="simulation-1",
                observed_at=now,
                image_width_px=640,
                image_height_px=480,
                rgb_sha256="c" * 64,
                depth_sha256="d" * 64,
                depth_encoding="32FC1_m",
                bbox_xyxy_px=(300, 220, 340, 260),
                object_label="part",
            ),
        )
        assert job.status == "queued"

        result = await service.submit_result(
            db,
            user_id="user",
            job_id=job.id,
            payload=RoboticsJobResultSubmit(
                result=RoboticsLocalizationResult(
                    result_type="object_localization",
                    observed_at=now,
                    object_label="part",
                    world_frame="world",
                    camera_frame="camera_optical",
                    transform_direction="world_T_camera",
                    translation_unit="m",
                    point_camera_m=(0, 0, 2),
                    point_world_m=(1, 2, 5),
                    covariance_world_m2=[
                        [0.01, 0, 0],
                        [0, 0.01, 0],
                        [0, 0, 0.01],
                    ],
                    depth_sample_m=2,
                    calibration_version_id=configuration.calibration_version_id,
                    calibration_checksum=configuration.calibration_checksum,
                    calibration_snapshot_checksum=configuration.calibration_snapshot_checksum,
                )
            ),
        )
        assert result.result.result_type == "object_localization"
        saved_job = await service.get_job(db, user_id="user", job_id=job.id)
        assert saved_job.status == "completed"
        assert saved_job.result_id == result.id
        saved_result = await service.get_job_result(db, user_id="user", job_id=job.id)
        assert saved_result.id == result.id
        listed_jobs = await service.list_jobs(db, user_id="user", job_status="completed")
        assert [(item.id, item.result_id) for item in listed_jobs] == [(job.id, result.id)]

        picking_job = await service.create_job(
            db,
            user_id="user",
            payload=RoboticsJobCreate(
                configuration_id=configuration.id,
                task="simulation_pick",
                simulation_frame_id="pick-session-17",
                object_label="crystal_asymmetric_pyramid_v1",
                simulation_scene_id="panda_table_pick_v1",
                simulation_seed=17,
                timeout_seconds=90,
            ),
        )
        assert picking_job.status == "queued"
        assert picking_job.input.observed_at is None
        claimed_job = await service.claim_job(
            db,
            user_id="user",
            job_id=picking_job.id,
        )
        assert claimed_job.status == "claimed"
        with pytest.raises(HTTPException, match="no longer queued"):
            await service.claim_job(
                db,
                user_id="user",
                job_id=picking_job.id,
            )
        event_times = [now + timedelta(seconds=index) for index in range(1, 7)]
        evidence = [
            RoboticsPickEvidence(
                stage="observing",
                occurred_at=event_times[0],
                summary="Target observed in synchronized RGB-D frame.",
                frame_id="camera:frame-1",
                observed_at=event_times[0],
                target_label="crystal_asymmetric_pyramid_v1",
                target_visible=True,
            ),
            RoboticsPickEvidence(
                stage="estimating_pose",
                occurred_at=event_times[1],
                summary="Pose estimate passed calibration and uncertainty gates.",
                frame_id="camera:frame-1",
                observed_at=event_times[1],
                pose_world_object=RoboticsTransform(
                    parent_frame="world",
                    child_frame="object",
                    translation_unit="m",
                    matrix=[
                        [1, 0, 0, 0.4],
                        [0, 1, 0, 0],
                        [0, 0, 1, 0.3],
                        [0, 0, 0, 1],
                    ],
                ),
                pose_covariance_camera=[
                    [0.000001 if row == column else 0 for column in range(6)] for row in range(6)
                ],
                calibration_snapshot_checksum=configuration.calibration_snapshot_checksum,
                reprojection_rmse_px=0.2,
            ),
            RoboticsPickEvidence(
                stage="planning",
                occurred_at=event_times[2],
                summary="MoveIt found a reachable collision-free trajectory.",
                reachable=True,
                planner_id="ompl",
                planning_time_ms=12.5,
                trajectory_checksum="e" * 64,
            ),
            RoboticsPickEvidence(
                stage="executing",
                occurred_at=event_times[3],
                summary="Arm and gripper actions completed in simulation.",
                controller_status="succeeded",
                execution_time_ms=35,
                gripper_closed=True,
            ),
            RoboticsPickEvidence(
                stage="verifying",
                occurred_at=event_times[4],
                summary="Observed target followed the gripper after lift.",
                grasp_verified=True,
                object_attached=True,
                following_error_m=0.005,
            ),
            RoboticsPickEvidence(
                stage="succeeded",
                occurred_at=event_times[5],
                summary="Simulation pick verified.",
                grasp_verified=True,
                object_attached=True,
                scene_id="panda_table_pick_v1",
                seed=17,
                duration_ms=100,
            ),
        ]
        result = RoboticsSimulationPickResult(
            result_type="simulation_pick",
            target_label="crystal_asymmetric_pyramid_v1",
            scene_id="panda_table_pick_v1",
            stack_version="ros_jazzy_gazebo_harmonic_moveit2",
            seed=17,
            started_at=event_times[0],
            completed_at=event_times[-1],
            duration_ms=100,
            grasp_verified=True,
            evidence=evidence,
        )
        final_job = claimed_job
        for index, event in enumerate(evidence):
            final_job = await service.transition_job(
                db,
                user_id="user",
                job_id=picking_job.id,
                payload=RoboticsJobTransition(
                    status=event.stage,
                    evidence=event,
                    result=result if index == len(evidence) - 1 else None,
                ),
            )
        assert final_job.status == "succeeded"
        assert final_job.result_id is not None
        assert [item.stage for item in final_job.evidence] == [
            "observing",
            "estimating_pose",
            "planning",
            "executing",
            "verifying",
            "succeeded",
        ]
        saved_pick_result = await service.get_job_result(
            db,
            user_id="user",
            job_id=picking_job.id,
        )
        assert saved_pick_result.result.result_type == "simulation_pick"

        cancellable_job = await service.create_job(
            db,
            user_id="user",
            payload=RoboticsJobCreate(
                configuration_id=configuration.id,
                task="simulation_pick",
                simulation_frame_id="pick-session-cancel",
                object_label="crystal_asymmetric_pyramid_v1",
                simulation_scene_id="panda_table_pick_v1",
                simulation_seed=18,
            ),
        )
        cancelled_job = await service.cancel_job(
            db,
            user_id="user",
            job_id=cancellable_job.id,
        )
        assert cancelled_job.status == "cancelled"
        assert cancelled_job.evidence[-1].stage == "cancelled"
