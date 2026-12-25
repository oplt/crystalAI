from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.crystal.permissions import authorize_project
from backend.modules.crystal.stations.models import CrystalStation


async def list_stations(
    db: AsyncSession, *, user_id: str, project_id: str | None = None
) -> list[CrystalStation]:
    if project_id:
        await authorize_project(db, user_id, project_id)
    stmt = select(CrystalStation).order_by(CrystalStation.created_at.desc())
    if project_id:
        stmt = stmt.where(CrystalStation.project_id == project_id)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create_station(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    name: str,
    description: str | None,
    location: str | None,
    station_status: str,
    config: dict,
) -> CrystalStation:
    await authorize_project(db, user_id, project_id, editor=True)
    if station_status not in {"active", "inactive", "maintenance"}:
        raise HTTPException(status_code=422, detail="Invalid station status.")
    entity = CrystalStation(
        project_id=project_id,
        name=name,
        description=description,
        location=location,
        status=station_status,
        config_json=config,
        created_by_id=user_id,
    )
    db.add(entity)
    try:
        await db.flush()
        await AuditRepository(db).log(
            "crystal.station.created",
            user_id=user_id,
            resource_type="crystal_station",
            resource_id=entity.id,
            metadata={"project_id": project_id},
        )
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Station '{name}' already exists in project.",
        ) from exc


async def get_station(db: AsyncSession, *, user_id: str, station_id: str) -> CrystalStation:
    entity = await db.get(CrystalStation, station_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Station not found.")
    await authorize_project(db, user_id, entity.project_id)
    return entity


async def update_station(
    db: AsyncSession, *, user_id: str, station_id: str, **changes
) -> CrystalStation:
    entity = await get_station(db, user_id=user_id, station_id=station_id)
    await authorize_project(db, user_id, entity.project_id, editor=True)
    if changes.get("status") is not None and changes["status"] not in {
        "active",
        "inactive",
        "maintenance",
    }:
        raise HTTPException(status_code=422, detail="Invalid station status.")
    for key, value in changes.items():
        if value is not None:
            setattr(entity, "config_json" if key == "config" else key, value)
    await db.flush()
    await AuditRepository(db).log(
        "crystal.station.updated",
        user_id=user_id,
        resource_type="crystal_station",
        resource_id=entity.id,
    )
    await db.commit()
    await db.refresh(entity)
    return entity


async def delete_station(db: AsyncSession, *, user_id: str, station_id: str) -> None:
    entity = await get_station(db, user_id=user_id, station_id=station_id)
    await authorize_project(db, user_id, entity.project_id, editor=True)
    await db.delete(entity)
    await AuditRepository(db).log(
        "crystal.station.deleted",
        user_id=user_id,
        resource_type="crystal_station",
        resource_id=station_id,
    )
    await db.commit()
