"""SQLAlchemy repository for Crystal model registry."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion


async def create_model(  # noqa: PLR0913
    db: AsyncSession,
    *,
    project_id: str,
    name: str,
    task_type: str,
    description: str | None,
    created_by_id: str,
    license_json: dict | None = None,
) -> CrystalModel:
    model = CrystalModel(
        project_id=project_id,
        name=name,
        task_type=task_type,
        description=description,
        license_json=license_json or {},
        created_by_id=created_by_id,
    )
    db.add(model)
    await db.flush()
    await db.refresh(model)
    return model


async def get_model(db: AsyncSession, model_id: str) -> CrystalModel | None:
    stmt = (
        select(CrystalModel)
        .options(selectinload(CrystalModel.versions))
        .where(CrystalModel.id == model_id)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_models_for_projects(
    db: AsyncSession, project_ids: list[str], *, limit: int = 100
) -> list[CrystalModel]:
    if not project_ids:
        return []
    stmt = (
        select(CrystalModel)
        .where(CrystalModel.project_id.in_(project_ids))
        .order_by(CrystalModel.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create_version(  # noqa: PLR0913
    db: AsyncSession,
    *,
    model_id: str,
    version: str,
    model_format: str,
    storage_key: str,
    checksum: str,
    metadata_json: dict,
    created_by_id: str,
) -> CrystalModelVersion:
    entity = CrystalModelVersion(
        model_id=model_id,
        version=version,
        format=model_format,
        storage_key=storage_key,
        checksum=checksum,
        metadata_json=metadata_json,
        created_by_id=created_by_id,
    )
    db.add(entity)
    await db.flush()
    await db.refresh(entity)
    return entity


async def get_version(db: AsyncSession, version_id: str) -> CrystalModelVersion | None:
    stmt = (
        select(CrystalModelVersion)
        .options(selectinload(CrystalModelVersion.model))
        .where(CrystalModelVersion.id == version_id)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_versions(db: AsyncSession, model_id: str) -> list[CrystalModelVersion]:
    stmt = (
        select(CrystalModelVersion)
        .where(CrystalModelVersion.model_id == model_id)
        .order_by(CrystalModelVersion.created_at.desc())
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def update_version_status(
    db: AsyncSession,
    version: CrystalModelVersion,
    *,
    status: str,
    validation_error: str | None = None,
    approved_by_id: str | None = None,
    approved_at: datetime | None = None,
) -> CrystalModelVersion:
    version.status = status
    version.validation_error = validation_error
    if approved_by_id is not None:
        version.approved_by_id = approved_by_id
    if approved_at is not None:
        version.approved_at = approved_at
    await db.flush()
    await db.refresh(version)
    return version
