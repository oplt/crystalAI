"""Workspace-scoped persistence for calibration versions."""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.calibration.models import CalibrationStatus, CrystalCalibration
from backend.modules.crystal.repository import workspace_select


async def create_calibration(  # noqa: PLR0913
    db: AsyncSession,
    *,
    station_id: str,
    camera_id: str | None,
    lens_id: str | None,
    version: str,
    geometry_json: dict,
    uncertainty_json: dict,
    checksum: str,
    status: str,
    notes: str | None,
    created_by_id: str,
) -> CrystalCalibration:
    entity = CrystalCalibration(
        station_id=station_id,
        camera_id=camera_id,
        lens_id=lens_id,
        version=version,
        geometry_json=geometry_json,
        uncertainty_json=uncertainty_json,
        checksum=checksum,
        status=status,
        notes=notes,
        created_by_id=created_by_id,
    )
    db.add(entity)
    await db.flush()
    await db.refresh(entity)
    return entity


async def get_calibration(db: AsyncSession, calibration_id: str) -> CrystalCalibration | None:
    stmt = (
        workspace_select(CrystalCalibration)
        .where(CrystalCalibration.id == calibration_id)
        .execution_options(populate_existing=True)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def find_version(
    db: AsyncSession,
    *,
    station_id: str,
    camera_id: str | None,
    lens_id: str | None,
    version: str,
) -> CrystalCalibration | None:
    conditions = [
        CrystalCalibration.station_id == station_id,
        CrystalCalibration.version == version,
    ]
    for column, value in (
        (CrystalCalibration.camera_id, camera_id),
        (CrystalCalibration.lens_id, lens_id),
    ):
        conditions.append(column.is_(None) if value is None else column == value)
    result = await db.execute(workspace_select(CrystalCalibration).where(*conditions))
    return result.scalar_one_or_none()


async def list_calibrations(
    db: AsyncSession,
    *,
    station_id: str | None = None,
    camera_id: str | None = None,
    lens_id: str | None = None,
    limit: int = 100,
) -> list[CrystalCalibration]:
    stmt = workspace_select(CrystalCalibration).order_by(CrystalCalibration.created_at.desc())
    for column, value in (
        (CrystalCalibration.station_id, station_id),
        (CrystalCalibration.camera_id, camera_id),
        (CrystalCalibration.lens_id, lens_id),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    result = await db.execute(stmt.limit(limit))
    return list(result.scalars().all())


async def update_calibration_status(
    db: AsyncSession,
    entity: CrystalCalibration,
    *,
    status: str,
    approved_by_id: str,
    approval_notes: str | None = None,
) -> CrystalCalibration:
    entity.status = status
    entity.approved_by_id = approved_by_id
    entity.approved_at = datetime.now(UTC) if status == CalibrationStatus.APPROVED.value else None
    if approval_notes is not None:
        entity.approval_notes = approval_notes
    await db.flush()
    await db.refresh(entity)
    return entity
