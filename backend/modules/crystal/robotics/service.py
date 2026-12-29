"""Application services for simulation-only robotics configurations and results."""

import hashlib
import hmac
import json
import math
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.calibration.models import CalibrationStatus
from backend.modules.crystal.calibration.schemas import CalibrationGeometry
from backend.modules.crystal.calibration.service import (
    get_approved_calibration,
    get_approved_calibration_record,
)
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.repository import workspace_get
from backend.modules.crystal.robotics import repository
from backend.modules.crystal.robotics.models import (
    CrystalRoboticsConfiguration,
    CrystalRoboticsJob,
    CrystalRoboticsResult,
)
from backend.modules.crystal.robotics.schemas import (
    PICK_STACK_VERSION,
    CameraIntrinsicsSnapshot,
    RoboticsConfigurationCreate,
    RoboticsConfigurationRead,
    RoboticsJobCreate,
    RoboticsJobRead,
    RoboticsJobResult,
    RoboticsJobResultSubmit,
    RoboticsJobTransition,
    RoboticsLocalizationResult,
    RoboticsPickEvidence,
    RoboticsPoseBenchmarkResult,
    RoboticsResultRead,
    RoboticsSimulationPickResult,
)
from backend.modules.crystal.stations.models import CrystalStation

FUTURE_OBSERVATION_TOLERANCE_SECONDS = 0.1
ROBOTICS_VECTOR_SIZE = 3
PICK_TRANSITIONS = {
    "queued": frozenset({"failed"}),
    "claimed": frozenset({"observing", "failed"}),
    "observing": frozenset({"estimating_pose", "failed"}),
    "estimating_pose": frozenset({"planning", "failed"}),
    "planning": frozenset({"executing", "failed"}),
    "executing": frozenset({"verifying", "failed"}),
    "verifying": frozenset({"succeeded", "failed"}),
    "cancel_requested": frozenset({"cancelled", "failed"}),
}
PICK_WORKSPACE_MIN_M = (0.25, -0.35, 0.025)
PICK_WORKSPACE_MAX_M = (0.65, 0.35, 0.55)
PICK_MAX_TRANSLATION_SIGMA_M = 0.015
PICK_MAX_ROTATION_SIGMA_RAD = 0.15
PICK_MAX_REPROJECTION_RMSE_PX = 3.0
PICK_MAX_FOLLOWING_ERROR_M = 0.03


def _canonical_checksum(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _configuration_response(entity: CrystalRoboticsConfiguration) -> RoboticsConfigurationRead:
    content = entity.configuration_json
    return RoboticsConfigurationRead(
        id=entity.id,
        name=entity.name,
        station_id=entity.station_id,
        camera_id=entity.camera_id,
        calibration_version_id=entity.calibration_version_id,
        calibration_checksum=entity.calibration_checksum,
        calibration_snapshot_checksum=entity.calibration_snapshot_checksum,
        configuration_checksum=entity.configuration_checksum,
        intrinsics=content["intrinsics"],
        world_T_camera=content["world_T_camera"],
        calibration_snapshot=content["calibration_snapshot"],
        pixel_sigma_px=entity.pixel_sigma_px,
        depth_sigma_m=entity.depth_sigma_m,
        max_observation_age_seconds=entity.max_observation_age_seconds,
        created_by_id=entity.created_by_id,
        created_at=entity.created_at,
        updated_at=entity.updated_at,
    )


def _job_response(entity: CrystalRoboticsJob, *, result_id: str | None = None) -> RoboticsJobRead:
    return RoboticsJobRead(
        id=entity.id,
        configuration_id=entity.configuration_id,
        configuration_checksum=entity.configuration_checksum,
        status=cast(Any, entity.status),
        input=RoboticsJobCreate.model_validate(entity.input_json),
        evidence=[
            RoboticsPickEvidence.model_validate(item) for item in (entity.evidence_json or [])
        ],
        result_id=result_id,
        created_by_id=entity.created_by_id,
        created_at=entity.created_at,
        completed_at=entity.completed_at,
    )


def _result_response(entity: CrystalRoboticsResult) -> RoboticsResultRead:
    result = RoboticsJobResultSubmit.model_validate({"result": entity.result_json}).result
    return RoboticsResultRead(
        id=entity.id,
        job_id=entity.job_id,
        created_at=entity.created_at,
        result=result,
    )


async def _verified_configuration(
    db: AsyncSession, configuration_id: str
) -> CrystalRoboticsConfiguration:
    entity = await repository.get_configuration(db, configuration_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Robotics configuration not found.")
    content = entity.configuration_json
    expected = _canonical_checksum(content)
    snapshot = content.get("calibration_snapshot", {})
    provenance = snapshot.get("provenance", {})
    expected_snapshot = _canonical_checksum(
        {
            "intrinsics": snapshot.get("intrinsics"),
            "world_T_camera": snapshot.get("world_T_camera"),
            "pixel_sigma_px": snapshot.get("pixel_sigma_px"),
            "depth_sigma_m": snapshot.get("depth_sigma_m"),
            "calibration_id": provenance.get("calibration_id"),
            "calibration_checksum": provenance.get("calibration_checksum"),
            "station_id": provenance.get("station_id"),
            "camera_id": provenance.get("camera_id"),
        }
    )
    if (
        not hmac.compare_digest(expected, entity.configuration_checksum)
        or not hmac.compare_digest(expected_snapshot, entity.calibration_snapshot_checksum)
        or content.get("name") != entity.name
        or content.get("station_id") != entity.station_id
        or content.get("camera_id") != entity.camera_id
        or content.get("calibration_version_id") != entity.calibration_version_id
        or content.get("calibration_checksum") != entity.calibration_checksum
        or content.get("calibration_snapshot_checksum") != entity.calibration_snapshot_checksum
        or provenance.get("calibration_id") != entity.calibration_version_id
        or provenance.get("calibration_checksum") != entity.calibration_checksum
        or provenance.get("snapshot_checksum") != entity.calibration_snapshot_checksum
        or provenance.get("station_id") != entity.station_id
        or provenance.get("camera_id") != entity.camera_id
        or snapshot.get("pixel_sigma_px") != entity.pixel_sigma_px
        or snapshot.get("depth_sigma_m") != entity.depth_sigma_m
        or content.get("pixel_sigma_px") != entity.pixel_sigma_px
        or content.get("depth_sigma_m") != entity.depth_sigma_m
        or content.get("max_observation_age_seconds") != entity.max_observation_age_seconds
    ):
        raise HTTPException(
            status_code=409,
            detail="Robotics configuration checksum does not match its content.",
        )
    return entity


async def _verify_approved_calibration(
    db: AsyncSession,
    *,
    configuration: CrystalRoboticsConfiguration,
):
    calibration = await get_approved_calibration_record(
        db, calibration_id=configuration.calibration_version_id
    )
    if (
        calibration.status != CalibrationStatus.APPROVED.value
        or calibration.station_id != configuration.station_id
        or calibration.camera_id != configuration.camera_id
        or not hmac.compare_digest(calibration.checksum, configuration.calibration_checksum)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Robotics job calibration is no longer approved or does not match its scope.",
        )
    return calibration


async def create_configuration(
    db: AsyncSession, *, user_id: str, payload: RoboticsConfigurationCreate
) -> RoboticsConfigurationRead:
    await authorize_crystal_operator(db, user_id, editor=True)
    station = await workspace_get(db, CrystalStation, payload.station_id)
    if station is None:
        raise HTTPException(status_code=404, detail="Station not found.")
    camera = await workspace_get(db, CrystalCamera, payload.camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found.")
    if camera.station_id != station.id:
        raise HTTPException(
            status_code=422,
            detail="Camera does not belong to the robotics station.",
        )
    calibration = await get_approved_calibration(
        db, user_id=user_id, calibration_id=payload.calibration_version_id
    )
    if calibration.station_id != station.id or calibration.camera_id != camera.id:
        raise HTTPException(
            status_code=422,
            detail="Approved calibration must match the robotics station and camera.",
        )
    if calibration.approved_at is None:
        raise HTTPException(
            status_code=409,
            detail="Approved calibration is missing its approval timestamp.",
        )
    try:
        geometry = CalibrationGeometry.model_validate(calibration.geometry_json)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail="Approved calibration geometry is invalid.",
        ) from exc
    focal_px = geometry.focal_length_mm / geometry.pixel_size_mm
    intrinsics = CameraIntrinsicsSnapshot(
        fx_px=focal_px,
        fy_px=focal_px,
        cx_px=geometry.principal_point_px[0],
        cy_px=geometry.principal_point_px[1],
        image_width_px=geometry.image_width_px,
        image_height_px=geometry.image_height_px,
        distortion_coefficients=geometry.distortion_coefficients,
    )
    intrinsics_json = intrinsics.model_dump(mode="json")
    world_T_camera_json = payload.world_T_camera.model_dump(mode="json")
    snapshot_checksum = _canonical_checksum(
        {
            "intrinsics": intrinsics_json,
            "world_T_camera": world_T_camera_json,
            "pixel_sigma_px": payload.pixel_sigma_px,
            "depth_sigma_m": payload.depth_sigma_m,
            "calibration_id": calibration.id,
            "calibration_checksum": calibration.checksum,
            "station_id": station.id,
            "camera_id": camera.id,
        }
    )
    calibration_snapshot = {
        "intrinsics": intrinsics_json,
        "world_T_camera": world_T_camera_json,
        "provenance": {
            "calibration_id": calibration.id,
            "calibration_checksum": calibration.checksum,
            "snapshot_checksum": snapshot_checksum,
            "status": CalibrationStatus.APPROVED.value,
            "station_id": station.id,
            "camera_id": camera.id,
            "approved_at": calibration.approved_at.isoformat(),
        },
        "pixel_sigma_px": payload.pixel_sigma_px,
        "depth_sigma_m": payload.depth_sigma_m,
    }
    configuration_json = {
        "name": payload.name,
        "station_id": station.id,
        "camera_id": camera.id,
        "calibration_version_id": calibration.id,
        "calibration_checksum": calibration.checksum,
        "intrinsics": intrinsics_json,
        "world_T_camera": world_T_camera_json,
        "calibration_snapshot_checksum": snapshot_checksum,
        "calibration_snapshot": calibration_snapshot,
        "pixel_sigma_px": payload.pixel_sigma_px,
        "depth_sigma_m": payload.depth_sigma_m,
        "max_observation_age_seconds": payload.max_observation_age_seconds,
    }
    configuration_checksum = _canonical_checksum(configuration_json)
    try:
        entity = await repository.create_configuration(
            db,
            {
                "name": payload.name,
                "station_id": station.id,
                "camera_id": camera.id,
                "calibration_version_id": calibration.id,
                "calibration_checksum": calibration.checksum,
                "calibration_snapshot_checksum": snapshot_checksum,
                "configuration_checksum": configuration_checksum,
                "configuration_json": configuration_json,
                "pixel_sigma_px": payload.pixel_sigma_px,
                "depth_sigma_m": payload.depth_sigma_m,
                "max_observation_age_seconds": payload.max_observation_age_seconds,
                "created_by_id": user_id,
            },
        )
        await db.commit()
        return _configuration_response(entity)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A robotics configuration with this name already exists for the camera.",
        ) from exc


async def list_configurations(
    db: AsyncSession, *, user_id: str, limit: int = 100, offset: int = 0
) -> list[RoboticsConfigurationRead]:
    await authorize_crystal_operator(db, user_id)
    entities = await repository.list_configurations(db, limit=limit, offset=offset)
    return [_configuration_response(entity) for entity in entities]


async def get_configuration(
    db: AsyncSession, *, user_id: str, configuration_id: str
) -> RoboticsConfigurationRead:
    await authorize_crystal_operator(db, user_id)
    entity = await _verified_configuration(db, configuration_id)
    return _configuration_response(entity)


def _validate_job_freshness(
    payload: RoboticsJobCreate, *, maximum_age_seconds: float, now: datetime | None = None
) -> None:
    if payload.observed_at is None:
        raise HTTPException(status_code=422, detail="An observation timestamp is required.")
    current = now or datetime.now(UTC)
    age_seconds = (current.astimezone(UTC) - payload.observed_at.astimezone(UTC)).total_seconds()
    if age_seconds < -FUTURE_OBSERVATION_TOLERANCE_SECONDS:
        raise HTTPException(
            status_code=422,
            detail="Robotics observation timestamp is in the future.",
        )
    if age_seconds > maximum_age_seconds:
        raise HTTPException(status_code=422, detail="Robotics observation is stale.")


async def create_job(
    db: AsyncSession, *, user_id: str, payload: RoboticsJobCreate
) -> RoboticsJobRead:
    await authorize_crystal_operator(db, user_id, editor=True)
    configuration = await _verified_configuration(db, payload.configuration_id)
    calibration = await _verify_approved_calibration(db, configuration=configuration)
    if payload.task != "simulation_pick":
        _validate_job_freshness(
            payload,
            maximum_age_seconds=configuration.max_observation_age_seconds,
        )
        intrinsics = configuration.configuration_json["intrinsics"]
        if (
            payload.image_width_px != intrinsics["image_width_px"]
            or payload.image_height_px != intrinsics["image_height_px"]
        ):
            raise HTTPException(
                status_code=422,
                detail="Simulation image dimensions do not match the approved calibration.",
            )
    if calibration.id != configuration.calibration_version_id:
        raise HTTPException(status_code=409, detail="Robotics calibration lineage changed.")
    entity = await repository.create_job(
        db,
        {
            "configuration_id": configuration.id,
            "configuration_checksum": configuration.configuration_checksum,
            "task": payload.task,
            "status": "queued",
            "simulation_frame_id": payload.simulation_frame_id,
            "observed_at": payload.observed_at,
            "input_json": payload.model_dump(mode="json"),
            "evidence_json": [],
            "created_by_id": user_id,
        },
    )
    await db.commit()
    return _job_response(entity)


async def claim_job(db: AsyncSession, *, user_id: str, job_id: str) -> RoboticsJobRead:
    """Atomically assign one queued simulation pick to exactly one worker."""
    await authorize_crystal_operator(db, user_id, editor=True)
    job = await repository.get_job(db, job_id, for_update=True)
    if job is None:
        raise HTTPException(status_code=404, detail="Robotics job not found.")
    if job.task != "simulation_pick":
        raise HTTPException(
            status_code=422,
            detail="Only simulation picking jobs can be claimed by a worker.",
        )
    if job.status != "queued":
        raise HTTPException(status_code=409, detail="Robotics job is no longer queued.")
    job.status = "claimed"
    await db.commit()
    return _job_response(job)


def _evidence_dict(evidence: RoboticsPickEvidence) -> dict[str, Any]:
    return evidence.model_dump(mode="json")


def _validate_pick_observation(
    job: CrystalRoboticsJob, evidence: RoboticsPickEvidence, _: list[RoboticsPickEvidence]
) -> None:
    request = RoboticsJobCreate.model_validate(job.input_json)
    if evidence.target_label != request.object_label:
        raise HTTPException(
            status_code=422,
            detail="Observed target label does not match the job.",
        )


def _validate_pick_pose(
    _: CrystalRoboticsJob,
    evidence: RoboticsPickEvidence,
    prior: list[RoboticsPickEvidence],
    configuration: CrystalRoboticsConfiguration,
) -> None:
    if not prior or prior[-1].stage != "observing" or prior[-1].target_visible is not True:
        raise HTTPException(
            status_code=409,
            detail="Pose estimation requires a visible target.",
        )
    if evidence.calibration_snapshot_checksum != configuration.calibration_snapshot_checksum:
        raise HTTPException(status_code=409, detail="Pose uses a different calibration snapshot.")
    pose = evidence.pose_world_object
    covariance = evidence.pose_covariance_camera
    if pose is None or covariance is None:
        raise HTTPException(status_code=422, detail="Pose evidence is incomplete.")
    position = [row[3] for row in pose.matrix[:3]]
    if any(
        value < low or value > high
        for value, low, high in zip(
            position, PICK_WORKSPACE_MIN_M, PICK_WORKSPACE_MAX_M, strict=True
        )
    ):
        raise HTTPException(
            status_code=422,
            detail="Estimated object pose is outside the workspace.",
        )
    for start, end, maximum, label in (
        (0, 3, PICK_MAX_ROTATION_SIGMA_RAD, "rotation"),
        (3, 6, PICK_MAX_TRANSLATION_SIGMA_M, "translation"),
    ):
        variance_bound = max(
            sum(abs(covariance[row][column]) for column in range(start, end))
            for row in range(start, end)
        )
        if math.sqrt(max(variance_bound, 0)) > maximum:
            raise HTTPException(
                status_code=422,
                detail=f"Estimated {label} uncertainty exceeds the picking limit.",
            )
    if (
        evidence.reprojection_rmse_px is None
        or evidence.reprojection_rmse_px > PICK_MAX_REPROJECTION_RMSE_PX
    ):
        raise HTTPException(status_code=422, detail="Pose reprojection error exceeds the limit.")


def _validate_pick_planning(
    _: CrystalRoboticsJob,
    __: RoboticsPickEvidence,
    prior: list[RoboticsPickEvidence],
) -> None:
    if not prior or prior[-1].stage != "estimating_pose":
        raise HTTPException(
            status_code=409,
            detail="Planning requires an accepted pose estimate.",
        )


def _validate_pick_execution(
    _: CrystalRoboticsJob,
    __: RoboticsPickEvidence,
    prior: list[RoboticsPickEvidence],
) -> None:
    if not prior or prior[-1].stage != "planning" or prior[-1].reachable is not True:
        raise HTTPException(status_code=409, detail="Execution requires a reachable plan.")


def _validate_pick_verification(
    _: CrystalRoboticsJob,
    __: RoboticsPickEvidence,
    prior: list[RoboticsPickEvidence],
) -> None:
    if (
        not prior
        or prior[-1].stage != "executing"
        or prior[-1].controller_status != "succeeded"
        or prior[-1].gripper_closed is not True
    ):
        raise HTTPException(status_code=409, detail="Verification requires successful execution.")


def _validate_pick_success(
    _: CrystalRoboticsJob,
    __: RoboticsPickEvidence,
    prior: list[RoboticsPickEvidence],
) -> None:
    if (
        not prior
        or prior[-1].stage != "verifying"
        or prior[-1].grasp_verified is not True
        or prior[-1].object_attached is not True
        or prior[-1].following_error_m is None
        or prior[-1].following_error_m > PICK_MAX_FOLLOWING_ERROR_M
    ):
        raise HTTPException(status_code=409, detail="Success requires measured grasp verification.")


def _validate_pick_transition(
    job: CrystalRoboticsJob,
    evidence: RoboticsPickEvidence,
    *,
    next_status: str,
    configuration: CrystalRoboticsConfiguration,
) -> None:
    if evidence.stage != next_status:
        raise HTTPException(status_code=422, detail="Evidence stage must match the job transition.")
    prior = [RoboticsPickEvidence.model_validate(item) for item in (job.evidence_json or [])]
    if prior and evidence.occurred_at < prior[-1].occurred_at:
        raise HTTPException(status_code=422, detail="Picking evidence timestamps must be ordered.")
    validators = {
        "observing": lambda: _validate_pick_observation(job, evidence, prior),
        "estimating_pose": lambda: _validate_pick_pose(job, evidence, prior, configuration),
        "planning": lambda: _validate_pick_planning(job, evidence, prior),
        "executing": lambda: _validate_pick_execution(job, evidence, prior),
        "verifying": lambda: _validate_pick_verification(job, evidence, prior),
        "succeeded": lambda: _validate_pick_success(job, evidence, prior),
    }
    if validator := validators.get(evidence.stage):
        validator()


def _validate_pick_result(
    job: CrystalRoboticsJob,
    evidence: RoboticsPickEvidence,
    result: RoboticsSimulationPickResult | None,
    evidence_json: list[dict[str, Any]],
) -> RoboticsSimulationPickResult:
    request = RoboticsJobCreate.model_validate(job.input_json)
    if (
        result is None
        or result.target_label != request.object_label
        or result.scene_id != request.simulation_scene_id
        or result.seed != request.simulation_seed
        or result.stack_version != PICK_STACK_VERSION
        or [item.model_dump(mode="json") for item in result.evidence] != evidence_json
        or result.duration_ms != evidence.duration_ms
    ):
        raise HTTPException(
            status_code=422,
            detail="Successful result does not match persisted evidence.",
        )
    return result


async def transition_job(
    db: AsyncSession,
    *,
    user_id: str,
    job_id: str,
    payload: RoboticsJobTransition,
) -> RoboticsJobRead:
    await authorize_crystal_operator(db, user_id, editor=True)
    job = await repository.get_job(db, job_id, for_update=True)
    if job is None:
        raise HTTPException(status_code=404, detail="Robotics job not found.")
    if job.task != "simulation_pick":
        raise HTTPException(
            status_code=422,
            detail="Only simulation picking jobs have workflow states.",
        )
    last_evidence = (job.evidence_json or [])[-1:]
    if job.status == payload.status and last_evidence:
        previous = RoboticsPickEvidence.model_validate(last_evidence[0])
        if previous == payload.evidence:
            result = await repository.get_result_for_job(db, job.id)
            return _job_response(job, result_id=result.id if result else None)
    if payload.status not in PICK_TRANSITIONS.get(job.status, frozenset()):
        raise HTTPException(
            status_code=409,
            detail=f"Invalid picking transition from {job.status} to {payload.status}.",
        )
    configuration = await _verified_configuration(db, job.configuration_id)
    _validate_pick_transition(
        job,
        payload.evidence,
        next_status=payload.status,
        configuration=configuration,
    )
    evidence_json = _evidence_dict(payload.evidence)
    job.evidence_json = [*(job.evidence_json or []), evidence_json]
    job.status = payload.status
    result_entity = None
    try:
        if payload.status == "succeeded":
            result = _validate_pick_result(
                job,
                payload.evidence,
                payload.result,
                job.evidence_json,
            )
            result_entity = await repository.create_result(
                db,
                job=job,
                result_json=result.model_dump(mode="json"),
            )
        elif payload.result is not None:
            raise HTTPException(
                status_code=422,
                detail="Only a succeeded workflow can include a successful result.",
            )
        if payload.status in {"succeeded", "failed", "cancelled"}:
            job.completed_at = datetime.now(UTC)
            job.error_message = payload.evidence.summary if payload.status == "failed" else None
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Picking workflow result already exists.",
        ) from exc
    return _job_response(job, result_id=result_entity.id if result_entity else None)


async def cancel_job(
    db: AsyncSession,
    *,
    user_id: str,
    job_id: str,
) -> RoboticsJobRead:
    await authorize_crystal_operator(db, user_id, editor=True)
    job = await repository.get_job(db, job_id, for_update=True)
    if job is None:
        raise HTTPException(status_code=404, detail="Robotics job not found.")
    if job.task != "simulation_pick":
        raise HTTPException(
            status_code=422,
            detail="Only simulation picking jobs can be cancelled.",
        )
    if job.status == "cancelled":
        return _job_response(job)
    if job.status == "cancel_requested":
        return _job_response(job)
    if job.status in {"succeeded", "failed", "completed"}:
        raise HTTPException(status_code=409, detail="A terminal robotics job cannot be cancelled.")
    if job.status == "queued":
        job.status = "cancelled"
        evidence = RoboticsPickEvidence(
            stage="cancelled",
            occurred_at=datetime.now(UTC),
            error_code="cancelled",
            summary="Cancelled before a simulation worker claimed the job.",
        )
        job.evidence_json = [*(job.evidence_json or []), _evidence_dict(evidence)]
        job.completed_at = datetime.now(UTC)
    else:
        job.status = "cancel_requested"
        evidence = RoboticsPickEvidence(
            stage="cancel_requested",
            occurred_at=datetime.now(UTC),
            error_code="cancelled",
            summary="Cancellation requested; the simulation worker must stop active actions.",
        )
        job.evidence_json = [*(job.evidence_json or []), _evidence_dict(evidence)]
    await db.commit()
    return _job_response(job)


def _close_vector(actual: tuple[float, float, float], expected: list[float]) -> bool:
    return len(expected) == ROBOTICS_VECTOR_SIZE and all(
        math.isclose(left, right, rel_tol=1e-6, abs_tol=1e-6)
        for left, right in zip(actual, expected, strict=True)
    )


def _apply_transform(matrix: list[list[float]], point: tuple[float, float, float]) -> list[float]:
    return [
        sum(matrix[row][column] * point[column] for column in range(3)) + matrix[row][3]
        for row in range(3)
    ]


def _validate_pose_result(
    result: RoboticsPoseBenchmarkResult,
    *,
    input_payload: RoboticsJobCreate,
    camera_transform: list[list[float]],
) -> None:
    if result.benchmark_id != input_payload.benchmark_id:
        raise HTTPException(status_code=422, detail="Pose benchmark does not match the job.")
    camera_T_object = result.camera_T_object.matrix
    expected_world_T_object = [
        [
            sum(camera_transform[row][index] * camera_T_object[index][column] for index in range(4))
            for column in range(4)
        ]
        for row in range(4)
    ]
    if any(
        not math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-6)
        for actual_row, expected_row in zip(
            result.world_T_object.matrix, expected_world_T_object, strict=True
        )
        for actual, expected in zip(actual_row, expected_row, strict=True)
    ):
        raise HTTPException(
            status_code=422,
            detail="Pose world_T_object must equal world_T_camera multiplied by camera_T_object.",
        )


def _validate_submitted_result(
    result: RoboticsJobResult,
    *,
    job: CrystalRoboticsJob,
    configuration: CrystalRoboticsConfiguration,
) -> None:
    if isinstance(result, RoboticsSimulationPickResult) or job.task == "simulation_pick":
        raise HTTPException(
            status_code=422,
            detail="Simulation picking results must be finalized through workflow transitions.",
        )
    expected_type = "object_localization" if job.task == "object_localization" else "pose_benchmark"
    if result.result_type != expected_type:
        raise HTTPException(status_code=422, detail="Result type does not match robotics job task.")
    if result.observed_at != job.observed_at:
        raise HTTPException(
            status_code=422,
            detail="Result timestamp does not match the submitted simulation observation.",
        )
    config = configuration.configuration_json
    if (
        result.calibration_version_id != configuration.calibration_version_id
        or not hmac.compare_digest(result.calibration_checksum, configuration.calibration_checksum)
        or not hmac.compare_digest(
            result.calibration_snapshot_checksum,
            configuration.calibration_snapshot_checksum,
        )
    ):
        raise HTTPException(status_code=409, detail="Result calibration provenance does not match.")

    input_payload = RoboticsJobCreate.model_validate(job.input_json)
    transform = config["world_T_camera"]["matrix"]
    if isinstance(result, RoboticsLocalizationResult):
        if result.object_label != input_payload.object_label:
            raise HTTPException(
                status_code=422,
                detail="Result object label does not match the job.",
            )
        if not _close_vector(
            result.point_world_m,
            _apply_transform(transform, result.point_camera_m),
        ):
            raise HTTPException(
                status_code=422,
                detail="world_T_camera result is inconsistent with the submitted point.",
            )
        if not math.isclose(
            result.depth_sample_m, result.point_camera_m[2], rel_tol=1e-6, abs_tol=1e-6
        ):
            raise HTTPException(
                status_code=422,
                detail="Depth sample must equal camera-frame z in meters.",
            )
        return

    if isinstance(result, RoboticsPoseBenchmarkResult):
        _validate_pose_result(
            result,
            input_payload=input_payload,
            camera_transform=transform,
        )


async def submit_result(
    db: AsyncSession,
    *,
    user_id: str,
    job_id: str,
    payload: RoboticsJobResultSubmit,
) -> RoboticsResultRead:
    await authorize_crystal_operator(db, user_id, editor=True)
    job = await repository.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Robotics job not found.")
    if job.status != "queued":
        raise HTTPException(status_code=409, detail="Robotics job is not awaiting a result.")
    configuration = await _verified_configuration(db, job.configuration_id)
    result = payload.result
    _validate_submitted_result(result, job=job, configuration=configuration)
    try:
        entity = await repository.create_result(
            db,
            job=job,
            result_json=result.model_dump(mode="json"),
        )
        job.status = "completed"
        job.completed_at = datetime.now(UTC)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A result was already recorded for this robotics job.",
        ) from exc
    return _result_response(entity)


async def list_jobs(
    db: AsyncSession,
    *,
    user_id: str,
    job_status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[RoboticsJobRead]:
    await authorize_crystal_operator(db, user_id)
    entities = await repository.list_jobs(
        db,
        status=job_status,
        limit=limit,
        offset=offset,
    )
    return [_job_response(entity, result_id=result_id) for entity, result_id in entities]


async def get_job(db: AsyncSession, *, user_id: str, job_id: str) -> RoboticsJobRead:
    await authorize_crystal_operator(db, user_id)
    entity = await repository.get_job(db, job_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Robotics job not found.")
    result = await repository.get_result_for_job(db, entity.id)
    return _job_response(entity, result_id=result.id if result else None)


async def get_result(db: AsyncSession, *, user_id: str, result_id: str) -> RoboticsResultRead:
    await authorize_crystal_operator(db, user_id)
    entity = await repository.get_result(db, result_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Robotics result not found.")
    return _result_response(entity)


async def get_job_result(db: AsyncSession, *, user_id: str, job_id: str) -> RoboticsResultRead:
    await authorize_crystal_operator(db, user_id)
    job = await repository.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Robotics job not found.")
    entity = await repository.get_result_for_job(db, job.id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Robotics result not found.")
    return _result_response(entity)
