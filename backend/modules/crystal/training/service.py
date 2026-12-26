import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.crystal.datasets.models import CrystalDatasetVersion, DatasetVersionStatus
from backend.modules.crystal.model_registry import repository as registry_repository
from backend.modules.crystal.model_registry import service as registry_service
from backend.modules.crystal.models import CRYSTAL_WORKSPACE_ID
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.repository import workspace_get, workspace_select
from backend.modules.crystal.training.dataset_validation import validate_training_snapshot
from backend.modules.crystal.training.models import (
    CrystalTrainingJob,
    CrystalTrainingOutbox,
    TrainingStatus,
)
from backend.modules.crystal.training.providers import get_training_provider


async def list_jobs(db: AsyncSession, *, user_id: str) -> list[CrystalTrainingJob]:
    await authorize_crystal_operator(db, user_id)
    stmt = workspace_select(CrystalTrainingJob).order_by(CrystalTrainingJob.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


async def get_job(db: AsyncSession, *, user_id: str, job_id: str) -> CrystalTrainingJob:
    await authorize_crystal_operator(db, user_id)
    entity = await workspace_get(db, CrystalTrainingJob, job_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Training job not found.")
    return entity


async def create_job(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    dataset_version_id: str,
    model_id: str | None,
    name: str,
    provider: str,
    config: dict[str, Any],
    idempotency_key: str | None = None,
    seed: int = 42,
    timeout_seconds: int = 1800,
    max_items: int = 10000,
) -> CrystalTrainingJob:
    await authorize_crystal_operator(db, user_id, editor=True)
    if provider not in {"local", "external"}:
        raise HTTPException(status_code=422, detail="Unsupported training provider.")
    if not idempotency_key:
        raise HTTPException(
            status_code=400, detail="Idempotency-Key is required for training submission."
        )

    dataset_version = await workspace_get(db, CrystalDatasetVersion, dataset_version_id)
    if dataset_version is None:
        raise HTTPException(status_code=404, detail="Dataset version not found.")
    if dataset_version.status != DatasetVersionStatus.PUBLISHED.value:
        raise HTTPException(
            status_code=409, detail="Training requires a published immutable dataset version."
        )
    try:
        validate_training_snapshot(dataset_version.manifest_json, dataset_version.checksum)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if dataset_version.test_count == 0 or dataset_version.validation_count == 0:
        raise HTTPException(
            status_code=400, detail="Dataset version has no held-out validation/test data."
        )
    if len(dataset_version.manifest_json.get("items", [])) > max_items:
        raise HTTPException(
            status_code=400, detail="Dataset exceeds the configured training item limit."
        )

    payload = {
        "dataset_version_id": dataset_version_id,
        "model_id": model_id,
        "name": name,
        "provider": provider,
        "config": config,
        "seed": seed,
        "timeout_seconds": timeout_seconds,
        "max_items": max_items,
    }
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()

    existing = await db.scalar(
        workspace_select(CrystalTrainingJob)
        .where(CrystalTrainingJob.created_by_id == user_id)
        .where(CrystalTrainingJob.idempotency_key == idempotency_key)
    )
    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise HTTPException(
                status_code=409, detail="Idempotency key reused for a different training request."
            )
        return existing

    normalized_config = {**config, "seed": seed}
    entity = CrystalTrainingJob(
        dataset_version_id=dataset_version_id,
        model_id=model_id,
        name=name,
        provider=provider,
        status=(
            TrainingStatus.WAITING_IMPORT.value
            if provider == "external"
            else TrainingStatus.QUEUED.value
        ),
        config_json=normalized_config,
        total_epochs=int(normalized_config.get("epochs", 50)),
        seed=seed,
        timeout_seconds=timeout_seconds,
        max_items=max_items,
        dataset_checksum=dataset_version.checksum,
        dataset_snapshot_json=dataset_version.manifest_json,
        dependency_versions_json={"python": "runtime-version-not-recorded"},
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
        created_by_id=user_id,
    )
    db.add(entity)
    await db.flush()

    if provider == "local":
        event = CrystalTrainingOutbox(
            job_id=entity.id,
            payload_json={"job_id": entity.id, "version": 1},
        )
        db.add(event)

    await AuditRepository(db).log(
        "crystal.training_job.created",
        user_id=user_id,
        resource_type="crystal_training_job",
        resource_id=entity.id,
        metadata={"dataset_version_id": dataset_version_id, "provider": provider},
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await db.scalar(
            workspace_select(CrystalTrainingJob)
            .where(CrystalTrainingJob.created_by_id == user_id)
            .where(CrystalTrainingJob.idempotency_key == idempotency_key)
        )
        if existing is not None:
            if existing.request_fingerprint == fingerprint:
                return existing
        raise HTTPException(status_code=409, detail="Training submission conflict.") from None
    await db.refresh(entity)
    return entity


async def cancel_job(db: AsyncSession, *, user_id: str, job_id: str) -> CrystalTrainingJob:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_job(db, user_id=user_id, job_id=job_id)
    statement = (
        update(CrystalTrainingJob)
        .where(CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID)
        .where(
            CrystalTrainingJob.id == job_id,
            CrystalTrainingJob.status.in_([TrainingStatus.QUEUED, TrainingStatus.RUNNING]),
        )
        .values(
            cancel_requested=True,
            status=TrainingStatus.CANCELLED.value,
            completed_at=datetime.now(UTC),
        )
        .returning(CrystalTrainingJob)
        .execution_options(populate_existing=True)
    )
    cancelled = (await db.execute(statement)).scalar_one_or_none()
    if cancelled is None:
        raise HTTPException(status_code=409, detail="Training job is already terminal.")
    entity = cancelled
    await AuditRepository(db).log(
        "crystal.training_job.cancelled",
        user_id=user_id,
        resource_type="crystal_training_job",
        resource_id=job_id,
    )
    await db.commit()
    await db.refresh(entity)
    return entity


async def execute_job(db: AsyncSession, *, job_id: str) -> CrystalTrainingJob | None:
    """Claim and execute one durable training job; no provider runs in the API process."""
    fresh = await workspace_get(db, CrystalTrainingJob, job_id)
    if fresh is None:
        return None
    if fresh.status != TrainingStatus.QUEUED.value:
        return None

    worker_id = f"celery-{datetime.now(UTC).timestamp()}"
    claimed = await claim_job(db, job_id=job_id, worker_id=worker_id)
    if claimed is None:
        return None

    dataset_version = await workspace_get(db, CrystalDatasetVersion, claimed.dataset_version_id)
    if dataset_version is None:
        claimed.status = TrainingStatus.FAILED.value
        claimed.error_message = "Published dataset snapshot is unavailable."
        claimed.completed_at = datetime.now(UTC)
        await db.commit()
        return claimed

    try:
        validate_training_snapshot(dataset_version.manifest_json, claimed.dataset_checksum)
    except ValueError as exc:
        claimed.status = TrainingStatus.FAILED.value
        claimed.error_message = str(exc)
        claimed.completed_at = datetime.now(UTC)
        claimed.lease_owner = None
        claimed.lease_expires_at = None
        await db.commit()
        return claimed

    provider = get_training_provider(claimed.provider)
    loop = asyncio.get_running_loop()

    async def fresh_cancel_check() -> bool:
        await db.refresh(claimed)
        now = datetime.now(UTC)
        if claimed.cancel_requested:
            return True
        if claimed.status != TrainingStatus.RUNNING.value:
            return True
        claimed.heartbeat_at = now
        claimed.lease_expires_at = now + timedelta(minutes=5)
        await db.commit()
        return False

    def cancellation_check() -> bool:
        future = asyncio.run_coroutine_threadsafe(fresh_cancel_check(), loop)
        return future.result(timeout=5)

    try:
        if claimed.provider == "external":
            result = await asyncio.to_thread(
                provider.execute,
                job_id=claimed.id,
                dataset_version=dataset_version,
                config=claimed.config_json,
            )
            claimed.status = TrainingStatus.WAITING_IMPORT.value
            claimed.metrics_json = result.metrics
            claimed.logs_json = result.logs
            claimed.portable_export_json = result.portable_export
            claimed.export_checksum = result.export_checksum
            claimed.completed_at = None
        else:
            result = await asyncio.to_thread(
                provider.execute,
                job_id=claimed.id,
                dataset_version=dataset_version,
                config=claimed.config_json,
                cancel_check=cancellation_check,
                timeout_seconds=claimed.timeout_seconds,
                max_items=claimed.max_items,
            )

            await db.refresh(claimed)
            if claimed.cancel_requested:
                claimed.status = TrainingStatus.CANCELLED.value
                claimed.completed_at = datetime.now(UTC)
                await db.commit()
                return claimed

            test_metrics = result.metrics.get("test", {})
            measured = any(
                test_metrics.get(key) is not None
                for key in ("map50", "map50_95", "precision", "recall")
            )
            if not measured:
                raise RuntimeError("No held-out test metrics were measured.")

            model = None
            if claimed.model_id:
                model = await registry_repository.get_model(db, claimed.model_id)
            if model is None:
                model = await registry_repository.create_model(
                    db,
                    name=f"{claimed.name}-trained",
                    task_type="object_detection",
                    description="Registered from a measured held-out training evaluation.",
                    created_by_id=claimed.created_by_id,
                )

            version = await registry_repository.create_version(
                db,
                model_id=model.id,
                version=f"train-{claimed.id[:8]}",
                model_format="onnx",
                storage_key=result.export_storage_key,
                checksum=result.export_checksum,
                metadata_json={
                    "task_type": "object_detection",
                    "image_size": claimed.config_json.get("image_size", 640),
                    "class_names": [
                        item["name"] for item in dataset_version.manifest_json.get("classes", [])
                    ],
                    "dataset_version_checksum": dataset_version.checksum,
                    "seed": claimed.seed,
                    "dependency_versions": result.portable_export.get("dependencies", {}),
                    "held_out_test_metrics": test_metrics,
                    "accuracy_claim": "measured_on_held_out_test_data",
                },
                created_by_id=claimed.created_by_id,
            )
            ready = await registry_service.validate_model_version(
                db, user_id=claimed.created_by_id, version_id=version.id
            )
            if ready.status != "ready":
                raise RuntimeError("Registered ONNX artifact failed validation.")
            approved = await registry_service.approve_model_version(
                db, user_id=claimed.created_by_id, version_id=ready.id
            )

            claimed.model_id = model.id
            claimed.model_version_id = approved.id
            claimed.status = TrainingStatus.COMPLETED.value
            claimed.metrics_json = result.metrics
            claimed.logs_json = result.logs[-100:]
            claimed.portable_export_json = result.portable_export
            claimed.export_storage_key = result.export_storage_key
            claimed.export_checksum = result.export_checksum
            claimed.evaluation_json = test_metrics
            claimed.dependency_versions_json = result.portable_export.get("dependencies", {})
            claimed.progress = 1.0
            claimed.completed_at = datetime.now(UTC)
            claimed.lease_owner = None
            claimed.lease_expires_at = None
    except TimeoutError:
        await db.refresh(claimed)
        claimed.status = TrainingStatus.FAILED.value
        claimed.error_message = "Training timed out."
        claimed.completed_at = datetime.now(UTC)
        claimed.lease_owner = None
        claimed.lease_expires_at = None
    except Exception:
        await db.refresh(claimed)
        if claimed.cancel_requested:
            claimed.status = TrainingStatus.CANCELLED.value
            claimed.error_message = None
        else:
            claimed.status = TrainingStatus.FAILED.value
            claimed.error_message = "Training failed. See the training job logs."
        claimed.completed_at = datetime.now(UTC)
        claimed.lease_owner = None
        claimed.lease_expires_at = None

    await db.commit()
    await db.refresh(claimed)
    return claimed


async def claim_job(
    db: AsyncSession,
    *,
    job_id: str,
    worker_id: str,
) -> CrystalTrainingJob | None:
    """Atomically claim a queued, uncancelled job for one worker."""
    now = datetime.now(UTC)
    statement = (
        update(CrystalTrainingJob)
        .where(CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID)
        .where(
            CrystalTrainingJob.id == job_id,
            CrystalTrainingJob.status == TrainingStatus.QUEUED.value,
            CrystalTrainingJob.cancel_requested.is_(False),
        )
        .values(
            status=TrainingStatus.RUNNING.value,
            started_at=now,
            heartbeat_at=now,
            lease_owner=worker_id,
            lease_expires_at=now + timedelta(minutes=5),
            attempt_count=CrystalTrainingJob.attempt_count + 1,
        )
        .returning(CrystalTrainingJob)
        .execution_options(populate_existing=True)
    )
    claimed = (await db.execute(statement)).scalar_one_or_none()
    await db.commit()
    return claimed


async def recover_stale_jobs(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Requeue expired running leases, unless cancellation was requested."""
    cutoff = now or datetime.now(UTC)
    statement = (
        update(CrystalTrainingJob)
        .where(CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID)
        .where(
            CrystalTrainingJob.status == TrainingStatus.RUNNING.value,
            CrystalTrainingJob.cancel_requested.is_(False),
            CrystalTrainingJob.lease_expires_at.is_not(None),
            CrystalTrainingJob.lease_expires_at < cutoff,
        )
        .values(
            status=TrainingStatus.QUEUED.value,
            lease_owner=None,
            lease_expires_at=None,
            heartbeat_at=None,
        )
        .returning(CrystalTrainingJob.id)
    )
    recovered = list((await db.execute(statement)).scalars().all())
    await db.commit()
    return len(recovered)


async def dispatch_training_outbox(db: AsyncSession, *, publisher: Any, limit: int = 100) -> int:
    """Publish pending outbox rows and mark terminal publication attempts safely."""

    now = datetime.now(UTC)
    rows = list(
        (
            await db.execute(
                workspace_select(CrystalTrainingOutbox)
                .where(CrystalTrainingOutbox.status == "pending")
                .where(CrystalTrainingOutbox.available_at <= now)
                .order_by(CrystalTrainingOutbox.created_at.asc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    published = 0
    for event in rows:
        try:
            publisher(job_id=event.job_id, event_id=event.event_id)
        except Exception:
            event.attempts += 1
            event.available_at = datetime.now(UTC) + timedelta(seconds=min(300, 2**event.attempts))
            event.last_error = "Broker publication failed."
            await db.commit()
            continue
        event.status = "published"
        event.published_at = datetime.now(UTC)
        event.last_error = None
        await db.commit()
        published += 1
    return published
