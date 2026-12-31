"""SQLAlchemy repository for Crystal model registry."""

from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.models import CRYSTAL_WORKSPACE_ID
from backend.modules.crystal.repository import workspace_select


async def create_model(
    db: AsyncSession,
    *,
    name: str,
    task_type: str,
    description: str | None,
    created_by_id: str,
    license_json: dict | None = None,
) -> CrystalModel:
    model = CrystalModel(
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
        workspace_select(CrystalModel)
        .options(selectinload(CrystalModel.versions))
        .where(CrystalModel.id == model_id)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def delete_model(db: AsyncSession, model: CrystalModel) -> None:
    await db.delete(model)
    await db.flush()


async def list_models(db: AsyncSession, *, limit: int = 100) -> list[CrystalModel]:
    stmt = (
        workspace_select(CrystalModel)
        .options(selectinload(CrystalModel.versions))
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
    provenance_json: dict | None = None,
    status: str = "uploaded",
    conversion_source_key: str | None = None,
    checkpoint_storage_key: str | None = None,
    checkpoint_checksum: str | None = None,
    checkpoint_size_bytes: int | None = None,
    checkpoint_format: str | None = None,
    checkpoint_metadata_json: dict | None = None,
    is_inference_only: bool = True,
) -> CrystalModelVersion:
    entity = CrystalModelVersion(
        model_id=model_id,
        version=version,
        format=model_format,
        storage_key=storage_key,
        conversion_source_key=conversion_source_key,
        checksum=checksum,
        metadata_json=metadata_json,
        provenance_json=provenance_json or {},
        status=status,
        created_by_id=created_by_id,
        checkpoint_storage_key=checkpoint_storage_key,
        checkpoint_checksum=checkpoint_checksum,
        checkpoint_size_bytes=checkpoint_size_bytes,
        checkpoint_format=checkpoint_format,
        checkpoint_metadata_json=checkpoint_metadata_json or {},
        is_inference_only=is_inference_only,
    )
    db.add(entity)
    await db.flush()
    await db.refresh(entity)
    return entity


async def delete_version(db: AsyncSession, version: CrystalModelVersion) -> None:
    await db.delete(version)
    await db.flush()


async def get_version(db: AsyncSession, version_id: str) -> CrystalModelVersion | None:
    stmt = (
        workspace_select(CrystalModelVersion)
        .options(selectinload(CrystalModelVersion.model))
        .where(CrystalModelVersion.id == version_id)
        .execution_options(populate_existing=True)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_versions(db: AsyncSession, model_id: str) -> list[CrystalModelVersion]:
    stmt = (
        workspace_select(CrystalModelVersion)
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
    values: dict[str, object] = {"status": status, "validation_error": validation_error}
    if approved_by_id is not None:
        values["approved_by_id"] = approved_by_id
    if approved_at is not None:
        values["approved_at"] = approved_at
    statement = (
        update(CrystalModelVersion)
        .where(CrystalModelVersion.workspace_id == CRYSTAL_WORKSPACE_ID)
        .where(CrystalModelVersion.id == version.id, CrystalModelVersion.status == version.status)
        .values(**values)
        .returning(CrystalModelVersion)
        .execution_options(populate_existing=True)
    )
    updated = (await db.execute(statement)).scalar_one_or_none()
    if updated is None:
        raise ModelVersionConflict("Model version changed concurrently.")
    return updated


async def finish_conversion(  # noqa: PLR0913 - atomic artifact/state update
    db: AsyncSession,
    *,
    version: CrystalModelVersion,
    source_key: str,
    status: str,
    checksum: str | None = None,
    metadata_json: dict | None = None,
    storage_key: str | None = None,
    validation_error: str | None = None,
    checkpoint_checksum: str | None = None,
    checkpoint_size_bytes: int | None = None,
    checkpoint_format: str | None = None,
    checkpoint_metadata_json: dict | None = None,
) -> CrystalModelVersion | None:
    values: dict[str, object] = {
        "status": status,
        "conversion_source_key": None,
        "validation_error": validation_error,
    }
    if checksum is not None:
        values["checksum"] = checksum
    if metadata_json is not None:
        values["metadata_json"] = metadata_json
    if storage_key is not None:
        values["storage_key"] = storage_key
    # Retain the trainable checkpoint independently of the inference artifact.
    # The source_key becomes the permanent checkpoint storage.
    if status == "uploaded" and source_key:
        values["checkpoint_storage_key"] = source_key
        if checkpoint_checksum is not None:
            values["checkpoint_checksum"] = checkpoint_checksum
        if checkpoint_size_bytes is not None:
            values["checkpoint_size_bytes"] = checkpoint_size_bytes
        if checkpoint_format is not None:
            values["checkpoint_format"] = checkpoint_format
        if checkpoint_metadata_json is not None:
            values["checkpoint_metadata_json"] = checkpoint_metadata_json
        values["is_inference_only"] = False
    if status == "conversion_failed":
        values.update(
            checkpoint_storage_key=None,
            checkpoint_checksum=None,
            checkpoint_size_bytes=None,
            checkpoint_format=None,
            checkpoint_metadata_json={"inspection_status": "failed"},
            is_inference_only=True,
        )
    statement = (
        update(CrystalModelVersion)
        .where(CrystalModelVersion.workspace_id == CRYSTAL_WORKSPACE_ID)
        .where(
            CrystalModelVersion.id == version.id,
            CrystalModelVersion.status == "converting",
            CrystalModelVersion.conversion_source_key == source_key,
        )
        .values(**values)
        .returning(CrystalModelVersion)
        .execution_options(populate_existing=True)
    )
    return (await db.execute(statement)).scalar_one_or_none()


class ModelVersionConflict(Exception):
    """The version no longer has the state read by the caller."""
