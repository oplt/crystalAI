from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.crystal.datasets.models import (
    CrystalDataset,
    CrystalDatasetVersion,
    DatasetVersionStatus,
)
from backend.modules.crystal.permissions import authorize_project
from backend.modules.crystal.training.models import (
    CrystalTrainingJob,
    TrainingStatus,
)
from backend.modules.crystal.training.providers import get_training_provider
from backend.workers.tasks import run_crystal_training_task


async def list_jobs(
    db: AsyncSession, *, user_id: str, project_id: str | None
) -> list[CrystalTrainingJob]:
    if project_id:
        await authorize_project(db, user_id, project_id)
    stmt = select(CrystalTrainingJob).order_by(CrystalTrainingJob.created_at.desc())
    if project_id:
        stmt = stmt.where(CrystalTrainingJob.project_id == project_id)
    return list((await db.execute(stmt)).scalars().all())


async def get_job(db: AsyncSession, *, user_id: str, job_id: str) -> CrystalTrainingJob:
    entity = await db.get(CrystalTrainingJob, job_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Training job not found.")
    await authorize_project(db, user_id, entity.project_id)
    return entity


async def create_job(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    dataset_version_id: str,
    model_id: str | None,
    name: str,
    provider: str,
    config: dict[str, Any],
) -> CrystalTrainingJob:
    await authorize_project(db, user_id, project_id, editor=True)
    version = await db.get(CrystalDatasetVersion, dataset_version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="Dataset version not found.")
    dataset = await db.get(CrystalDataset, version.dataset_id)
    if dataset is None or dataset.project_id != project_id:
        raise HTTPException(status_code=404, detail="Dataset version not found in project.")
    if version.status != DatasetVersionStatus.PUBLISHED.value:
        raise HTTPException(
            status_code=409, detail="Training requires a published immutable dataset version."
        )
    entity = CrystalTrainingJob(
        project_id=project_id,
        dataset_version_id=dataset_version_id,
        model_id=model_id,
        name=name,
        provider=provider,
        status=TrainingStatus.QUEUED.value,
        config_json=config,
        total_epochs=int(config.get("epochs", 50)),
        created_by_id=user_id,
    )
    db.add(entity)
    await db.flush()
    await AuditRepository(db).log(
        "crystal.training_job.created",
        user_id=user_id,
        resource_type="crystal_training_job",
        resource_id=entity.id,
        metadata={"dataset_version_id": dataset_version_id, "provider": provider},
    )
    await db.commit()
    await db.refresh(entity)
    try:
        run_crystal_training_task.apply_async(kwargs={"job_id": entity.id})
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Training queue is unavailable.") from exc
    return entity


async def cancel_job(db: AsyncSession, *, user_id: str, job_id: str) -> CrystalTrainingJob:
    entity = await get_job(db, user_id=user_id, job_id=job_id)
    await authorize_project(db, user_id, entity.project_id, editor=True)
    if entity.status in {
        TrainingStatus.COMPLETED.value,
        TrainingStatus.FAILED.value,
        TrainingStatus.CANCELLED.value,
    }:
        raise HTTPException(
            status_code=409, detail=f"Cannot cancel job in '{entity.status}' state."
        )
    entity.cancel_requested = True
    entity.status = TrainingStatus.CANCELLED.value
    entity.completed_at = datetime.now(UTC)
    await db.flush()
    await AuditRepository(db).log(
        "crystal.training_job.cancelled",
        user_id=user_id,
        resource_type="crystal_training_job",
        resource_id=job_id,
    )
    await db.commit()
    await db.refresh(entity)
    return entity


async def execute_job(db: AsyncSession, *, job_id: str) -> CrystalTrainingJob:
    entity = await db.get(CrystalTrainingJob, job_id)
    if entity is None:
        return None
    if entity.cancel_requested or entity.status in {
        TrainingStatus.CANCELLED.value,
        TrainingStatus.COMPLETED.value,
        TrainingStatus.FAILED.value,
    }:
        return entity
    version = await db.get(CrystalDatasetVersion, entity.dataset_version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="Dataset version not found.")
    entity.status = TrainingStatus.RUNNING.value
    entity.started_at = datetime.now(UTC)
    entity.progress = 0.0
    await db.flush()
    await db.commit()

    provider = get_training_provider(entity.provider)
    try:
        result = provider.execute(job_id=job_id, dataset_version=version, config=entity.config_json)
        if entity.cancel_requested:
            entity.status = TrainingStatus.CANCELLED.value
            entity.completed_at = datetime.now(UTC)
        else:
            entity.status = TrainingStatus.COMPLETED.value
            entity.progress = 100.0
            entity.current_epoch = entity.total_epochs
            entity.metrics_json = result.metrics
            entity.logs_json = result.logs
            entity.portable_export_json = result.portable_export
            entity.export_storage_key = result.export_storage_key
            entity.export_checksum = result.export_checksum
            entity.completed_at = datetime.now(UTC)
    except Exception as exc:
        entity.status = TrainingStatus.FAILED.value
        entity.error_message = str(exc)
        entity.completed_at = datetime.now(UTC)
    await db.flush()
    await db.commit()
    await db.refresh(entity)
    return entity
