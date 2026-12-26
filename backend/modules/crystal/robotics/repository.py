"""Workspace-scoped persistence for simulation robotics jobs."""

from datetime import datetime
from typing import Any, TypedDict

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.repository import workspace_select
from backend.modules.crystal.robotics.models import (
    CrystalRoboticsConfiguration,
    CrystalRoboticsJob,
    CrystalRoboticsResult,
)


class RoboticsConfigurationValues(TypedDict):
    name: str
    station_id: str
    camera_id: str
    calibration_version_id: str
    calibration_checksum: str
    calibration_snapshot_checksum: str
    configuration_checksum: str
    configuration_json: dict[str, Any]
    pixel_sigma_px: float
    depth_sigma_m: float
    max_observation_age_seconds: float
    created_by_id: str


class RoboticsJobValues(TypedDict):
    configuration_id: str
    configuration_checksum: str
    task: str
    status: str
    simulation_frame_id: str
    observed_at: datetime | None
    input_json: dict[str, Any]
    evidence_json: list[dict[str, Any]]
    created_by_id: str


async def create_configuration(
    db: AsyncSession,
    values: RoboticsConfigurationValues,
) -> CrystalRoboticsConfiguration:
    entity = CrystalRoboticsConfiguration(**values)
    db.add(entity)
    await db.flush()
    await db.refresh(entity)
    return entity


async def get_configuration(
    db: AsyncSession, configuration_id: str
) -> CrystalRoboticsConfiguration | None:
    result = await db.execute(
        workspace_select(CrystalRoboticsConfiguration).where(
            CrystalRoboticsConfiguration.id == configuration_id
        )
    )
    return result.scalar_one_or_none()


async def list_configurations(
    db: AsyncSession, *, limit: int, offset: int
) -> list[CrystalRoboticsConfiguration]:
    result = await db.execute(
        workspace_select(CrystalRoboticsConfiguration)
        .order_by(CrystalRoboticsConfiguration.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all())


async def create_job(
    db: AsyncSession,
    values: RoboticsJobValues,
) -> CrystalRoboticsJob:
    entity = CrystalRoboticsJob(**values)
    db.add(entity)
    await db.flush()
    await db.refresh(entity)
    return entity


async def get_job(
    db: AsyncSession, job_id: str, *, for_update: bool = False
) -> CrystalRoboticsJob | None:
    stmt = workspace_select(CrystalRoboticsJob).where(CrystalRoboticsJob.id == job_id)
    if for_update:
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_jobs(
    db: AsyncSession,
    *,
    status: str | None,
    limit: int,
    offset: int,
) -> list[tuple[CrystalRoboticsJob, str | None]]:
    stmt = (
        workspace_select(CrystalRoboticsJob)
        .outerjoin(
            CrystalRoboticsResult,
            CrystalRoboticsResult.job_id == CrystalRoboticsJob.id,
        )
        .add_columns(CrystalRoboticsResult.id)
    )
    if status is not None:
        stmt = stmt.where(CrystalRoboticsJob.status == status)
    result = await db.execute(
        stmt.order_by(CrystalRoboticsJob.created_at.desc()).limit(limit).offset(offset)
    )
    return [(row[0], row[1]) for row in result.all()]


async def create_result(
    db: AsyncSession,
    *,
    job: CrystalRoboticsJob,
    result_json: dict[str, Any],
) -> CrystalRoboticsResult:
    entity = CrystalRoboticsResult(
        job_id=job.id,
        result_type=job.task,
        result_json=result_json,
    )
    db.add(entity)
    await db.flush()
    await db.refresh(entity)
    return entity


async def get_result_for_job(db: AsyncSession, job_id: str) -> CrystalRoboticsResult | None:
    result = await db.execute(
        workspace_select(CrystalRoboticsResult).where(CrystalRoboticsResult.job_id == job_id)
    )
    return result.scalar_one_or_none()


async def get_result(db: AsyncSession, result_id: str) -> CrystalRoboticsResult | None:
    result = await db.execute(
        workspace_select(CrystalRoboticsResult).where(CrystalRoboticsResult.id == result_id)
    )
    return result.scalar_one_or_none()
