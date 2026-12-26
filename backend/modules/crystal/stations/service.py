from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.repository import workspace_get, workspace_select
from backend.modules.crystal.stations.models import CrystalStation


async def list_stations(db: AsyncSession, *, user_id: str) -> list[CrystalStation]:
    await authorize_crystal_operator(db, user_id)
    stmt = workspace_select(CrystalStation).order_by(CrystalStation.created_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create_station(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    name: str,
    description: str | None,
    location: str | None,
    station_status: str,
    config: dict,
) -> CrystalStation:
    await authorize_crystal_operator(db, user_id, editor=True)
    if station_status not in {"active", "inactive", "maintenance"}:
        raise HTTPException(status_code=422, detail="Invalid station status.")
    entity = CrystalStation(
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
        )
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Station '{name}' already exists.",
        ) from exc


async def get_station(db: AsyncSession, *, user_id: str, station_id: str) -> CrystalStation:
    await authorize_crystal_operator(db, user_id)
    entity = await workspace_get(db, CrystalStation, station_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Station not found.")
    return entity


async def update_station(
    db: AsyncSession, *, user_id: str, station_id: str, **changes
) -> CrystalStation:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_station(db, user_id=user_id, station_id=station_id)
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
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_station(db, user_id=user_id, station_id=station_id)
    await db.delete(entity)
    await AuditRepository(db).log(
        "crystal.station.deleted",
        user_id=user_id,
        resource_type="crystal_station",
        resource_id=station_id,
    )
    await db.commit()
