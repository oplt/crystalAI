"""Conditional writes and retry/outbox leases for training recovery."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.models import CRYSTAL_WORKSPACE_ID
from backend.modules.crystal.training.models import (
    CrystalTrainingJob,
    CrystalTrainingOutbox,
    TrainingStatus,
)


async def lock_import_job(db: AsyncSession, job: CrystalTrainingJob) -> None:
    """Refresh an authorized job under a row lock for the caller-owned import transaction."""
    await db.refresh(job, with_for_update=True)


MAX_TRAINING_ATTEMPTS = 5
TRAINING_LEASE_SECONDS = 300
OUTBOX_LEASE_SECONDS = 300


@dataclass(frozen=True, slots=True)
class TrainingAttempt:
    """Immutable identity of one claimed training generation."""

    job_id: str
    lease_owner: str
    attempt_count: int

    @classmethod
    def from_job(cls, job: CrystalTrainingJob) -> TrainingAttempt:
        if not job.lease_owner:
            raise ValueError("A claimed training job must have a lease owner.")
        return cls(
            job_id=job.id,
            lease_owner=job.lease_owner,
            attempt_count=job.attempt_count,
        )


def _same_attempt(
    job_id: str,
    lease_owner: str | None,
    attempt_count: int,
    *,
    now: datetime | None = None,
    require_live_lease: bool = True,
):
    """Match the authoritative row, including its current attempt generation."""
    cutoff = now or datetime.now(UTC)
    predicates = (
        CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
        CrystalTrainingJob.id == job_id,
        CrystalTrainingJob.lease_owner == lease_owner,
        CrystalTrainingJob.attempt_count == attempt_count,
        CrystalTrainingJob.status == TrainingStatus.RUNNING.value,
    )
    if require_live_lease:
        predicates += (CrystalTrainingJob.lease_expires_at > cutoff,)
    return predicates


def _clear_lease_values() -> dict[str, Any]:
    return {
        "lease_owner": None,
        "lease_expires_at": None,
        "heartbeat_at": None,
    }


async def claim_job(
    db: AsyncSession,
    *,
    job_id: str,
    worker_id: str,
    expected_attempt: int | None = None,
    now: datetime | None = None,
) -> CrystalTrainingJob | None:
    """Claim one queued generation and return a detached immutable snapshot.

    Terminal queued states are repaired in the same transaction as the claim.
    ``expected_attempt`` is the next generation carried by an outbox message;
    old broker deliveries therefore cannot claim a newer retry.
    """
    if not worker_id:
        raise ValueError("A training worker identity is required.")
    if expected_attempt is not None and expected_attempt < 1:
        raise ValueError("The expected training attempt must be positive.")
    cutoff = now or datetime.now(UTC)
    try:
        await db.execute(
            update(CrystalTrainingJob)
            .where(
                CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
                CrystalTrainingJob.id == job_id,
                CrystalTrainingJob.status == TrainingStatus.QUEUED.value,
                CrystalTrainingJob.cancel_requested.is_(True),
            )
            .values(
                status=TrainingStatus.CANCELLED.value,
                completed_at=cutoff,
                **_clear_lease_values(),
            )
        )
        await db.execute(
            update(CrystalTrainingJob)
            .where(
                CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
                CrystalTrainingJob.id == job_id,
                CrystalTrainingJob.status == TrainingStatus.QUEUED.value,
                CrystalTrainingJob.cancel_requested.is_(False),
                CrystalTrainingJob.attempt_count >= MAX_TRAINING_ATTEMPTS,
            )
            .values(
                status=TrainingStatus.FAILED.value,
                error_message="Maximum training attempts exceeded.",
                completed_at=cutoff,
                **_clear_lease_values(),
            )
        )
        predicates = [
            CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
            CrystalTrainingJob.id == job_id,
            CrystalTrainingJob.status == TrainingStatus.QUEUED.value,
            CrystalTrainingJob.cancel_requested.is_(False),
            CrystalTrainingJob.attempt_count < MAX_TRAINING_ATTEMPTS,
        ]
        if expected_attempt is not None:
            predicates.append(CrystalTrainingJob.attempt_count + 1 == expected_attempt)
        statement = (
            update(CrystalTrainingJob)
            .where(*predicates)
            .values(
                status=TrainingStatus.RUNNING.value,
                started_at=cutoff,
                completed_at=None,
                error_message=None,
                heartbeat_at=cutoff,
                lease_owner=worker_id,
                lease_expires_at=cutoff + timedelta(seconds=TRAINING_LEASE_SECONDS),
                attempt_count=CrystalTrainingJob.attempt_count + 1,
            )
            .returning(CrystalTrainingJob)
            .execution_options(populate_existing=True)
        )
        claimed = (await db.execute(statement)).scalar_one_or_none()
        if claimed is not None:
            # Do not let a later commit expire or refresh this claim into a
            # different generation. The service uses this snapshot throughout
            # the provider call and all conditional writes use TrainingAttempt.
            db.expunge(claimed)
        await db.commit()
        return claimed
    except Exception:
        await db.rollback()
        raise


async def heartbeat_job(
    db: AsyncSession,
    *,
    job_id: str,
    lease_owner: str,
    attempt_count: int,
    now: datetime | None = None,
) -> bool:
    """Extend only the live, unexpired lease owned by this exact attempt."""
    cutoff = now or datetime.now(UTC)
    statement = (
        update(CrystalTrainingJob)
        .where(*_same_attempt(job_id, lease_owner, attempt_count, now=cutoff))
        .where(
            CrystalTrainingJob.cancel_requested.is_(False),
        )
        .values(
            heartbeat_at=cutoff,
            lease_expires_at=cutoff + timedelta(seconds=TRAINING_LEASE_SECONDS),
        )
    )
    try:
        result = await db.execute(statement)
        await db.commit()
        return cast(CursorResult[Any], result).rowcount == 1
    except Exception:
        await db.rollback()
        raise


async def is_attempt_active(
    db: AsyncSession,
    *,
    job_id: str,
    lease_owner: str,
    attempt_count: int,
) -> bool:
    """Return whether the exact generation is still running and uncancelled."""
    cutoff = datetime.now(UTC)
    result = await db.execute(
        select(CrystalTrainingJob.id).where(
            *_same_attempt(job_id, lease_owner, attempt_count, now=cutoff),
            CrystalTrainingJob.cancel_requested.is_(False),
        )
    )
    return result.scalar_one_or_none() == job_id


async def finalize_waiting_import(  # noqa: PLR0913
    db: AsyncSession,
    *,
    job_id: str,
    lease_owner: str,
    attempt_count: int,
    metrics: dict[str, Any],
    logs: list[str],
    portable_export: dict[str, Any],
    export_storage_key: str | None,
    export_checksum: str | None,
    commit: bool = True,
) -> bool:
    cutoff = datetime.now(UTC)
    statement = (
        update(CrystalTrainingJob)
        .where(*_same_attempt(job_id, lease_owner, attempt_count, now=cutoff))
        .where(CrystalTrainingJob.cancel_requested.is_(False))
        .values(
            status=TrainingStatus.WAITING_IMPORT.value,
            metrics_json=metrics,
            logs_json=logs[-100:],
            portable_export_json=portable_export,
            export_storage_key=export_storage_key,
            export_checksum=export_checksum,
            completed_at=None,
            error_message=None,
            **_clear_lease_values(),
        )
    )
    result = await db.execute(statement)
    if commit:
        await db.commit()
    return cast(CursorResult[Any], result).rowcount == 1


async def cancel_job(
    db: AsyncSession,
    *,
    job_id: str,
    lease_owner: str | None = None,
    attempt_count: int | None = None,
) -> CrystalTrainingJob | None:
    """Cancel a job, optionally fencing a worker to its original attempt."""
    if (lease_owner is None) != (attempt_count is None):
        raise ValueError("Cancellation identity requires both lease owner and attempt.")
    if lease_owner is not None and not lease_owner:
        raise ValueError("A cancellation lease owner must not be empty.")
    if lease_owner is not None and attempt_count is not None:
        predicates = _same_attempt(job_id, lease_owner, attempt_count)
    else:
        predicates = (
            CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
            CrystalTrainingJob.id == job_id,
            CrystalTrainingJob.status.in_(
                [
                    TrainingStatus.QUEUED.value,
                    TrainingStatus.RUNNING.value,
                    TrainingStatus.WAITING_IMPORT.value,
                ]
            ),
        )
    now = datetime.now(UTC)
    statement = (
        update(CrystalTrainingJob)
        .where(*predicates)
        .values(
            cancel_requested=True,
            status=TrainingStatus.CANCELLED.value,
            completed_at=now,
            **_clear_lease_values(),
        )
        .returning(CrystalTrainingJob)
        .execution_options(populate_existing=True)
    )
    cancelled = (await db.execute(statement)).scalar_one_or_none()
    await db.commit()
    return cancelled


async def finalize_success(  # noqa: PLR0913
    db: AsyncSession,
    *,
    job_id: str,
    lease_owner: str,
    attempt_count: int,
    model_id: str,
    model_version_id: str,
    metrics: dict[str, Any],
    logs: list[str],
    portable_export: dict[str, Any],
    export_storage_key: str | None,
    export_checksum: str | None,
    evaluation: dict[str, Any],
    dependencies: dict[str, Any],
    commit: bool = True,
) -> bool:
    now = datetime.now(UTC)
    statement = (
        update(CrystalTrainingJob)
        .where(*_same_attempt(job_id, lease_owner, attempt_count, now=now))
        .where(CrystalTrainingJob.cancel_requested.is_(False))
        .values(
            model_id=model_id,
            model_version_id=model_version_id,
            status=TrainingStatus.COMPLETED.value,
            metrics_json=metrics,
            logs_json=logs[-100:],
            portable_export_json=portable_export,
            export_storage_key=export_storage_key,
            export_checksum=export_checksum,
            evaluation_json=evaluation,
            dependency_versions_json=dependencies,
            progress=1.0,
            completed_at=now,
            error_message=None,
            **_clear_lease_values(),
        )
    )
    result = await db.execute(statement)
    if commit:
        await db.commit()
    return cast(CursorResult[Any], result).rowcount == 1


async def finalize_cancelled(
    db: AsyncSession,
    *,
    job_id: str,
    lease_owner: str,
    attempt_count: int,
    commit: bool = True,
) -> bool:
    now = datetime.now(UTC)
    statement = (
        update(CrystalTrainingJob)
        .where(*_same_attempt(job_id, lease_owner, attempt_count, now=now))
        .where(CrystalTrainingJob.cancel_requested.is_(True))
        .values(
            status=TrainingStatus.CANCELLED.value,
            error_message=None,
            completed_at=now,
            **_clear_lease_values(),
        )
    )
    result = await db.execute(statement)
    if commit:
        await db.commit()
    return cast(CursorResult[Any], result).rowcount == 1


async def finalize_failure(
    db: AsyncSession,
    *,
    job_id: str,
    lease_owner: str,
    attempt_count: int,
    error_message: str,
    now: datetime | None = None,
) -> str:
    """Finalize or requeue one attempt while holding its authoritative row lock."""
    cutoff = now or datetime.now(UTC)
    try:
        row = (
            await db.execute(
                select(
                    CrystalTrainingJob.status,
                    CrystalTrainingJob.cancel_requested,
                    CrystalTrainingJob.lease_owner,
                    CrystalTrainingJob.attempt_count,
                    CrystalTrainingJob.lease_expires_at,
                )
                .where(
                    CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
                    CrystalTrainingJob.id == job_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        if (
            row is None
            or row.status != TrainingStatus.RUNNING.value
            or row.lease_owner != lease_owner
            or row.attempt_count != attempt_count
            or row.lease_expires_at is None
            or row.lease_expires_at <= cutoff
        ):
            await db.rollback()
            return "stale"

        if row.cancel_requested:
            result = await db.execute(
                update(CrystalTrainingJob)
                .where(*_same_attempt(job_id, lease_owner, attempt_count, now=cutoff))
                .values(
                    status=TrainingStatus.CANCELLED.value,
                    error_message=None,
                    completed_at=cutoff,
                    **_clear_lease_values(),
                )
            )
            await db.commit()
            return "cancelled" if cast(CursorResult[Any], result).rowcount == 1 else "stale"

        if attempt_count >= MAX_TRAINING_ATTEMPTS:
            result = await db.execute(
                update(CrystalTrainingJob)
                .where(*_same_attempt(job_id, lease_owner, attempt_count, now=cutoff))
                .values(
                    status=TrainingStatus.FAILED.value,
                    error_message="Maximum training attempts exceeded.",
                    completed_at=cutoff,
                    **_clear_lease_values(),
                )
            )
            await db.commit()
            return "failed" if cast(CursorResult[Any], result).rowcount == 1 else "stale"

        result = await db.execute(
            update(CrystalTrainingJob)
            .where(*_same_attempt(job_id, lease_owner, attempt_count, now=cutoff))
            .values(
                status=TrainingStatus.QUEUED.value,
                error_message=error_message,
                completed_at=None,
                **_clear_lease_values(),
            )
        )
        if cast(CursorResult[Any], result).rowcount != 1:
            await db.rollback()
            return "stale"
        db.add(
            CrystalTrainingOutbox(
                event_id=str(uuid4()),
                job_id=job_id,
                payload_json={
                    "job_id": job_id,
                    "version": 1,
                    "attempt": attempt_count + 1,
                },
            )
        )
        await db.commit()
        return "requeued"
    except Exception:
        await db.rollback()
        raise


async def recover_stale_jobs(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    limit: int = 100,
) -> int:
    """Recover expired attempts and redispatch stale queued work atomically."""
    if limit < 1:
        raise ValueError("Recovery limit must be positive.")
    cutoff = now or datetime.now(UTC)
    recovered = 0
    try:
        cancelled_queued = list(
            (
                await db.execute(
                    update(CrystalTrainingJob)
                    .where(
                        CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
                        CrystalTrainingJob.status == TrainingStatus.QUEUED.value,
                        CrystalTrainingJob.cancel_requested.is_(True),
                    )
                    .values(
                        status=TrainingStatus.CANCELLED.value,
                        error_message=None,
                        completed_at=cutoff,
                        **_clear_lease_values(),
                    )
                    .returning(CrystalTrainingJob.id)
                )
            )
            .scalars()
            .all()
        )
        recovered += len(cancelled_queued)
        failed_queued = list(
            (
                await db.execute(
                    update(CrystalTrainingJob)
                    .where(
                        CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
                        CrystalTrainingJob.status == TrainingStatus.QUEUED.value,
                        CrystalTrainingJob.cancel_requested.is_(False),
                        CrystalTrainingJob.attempt_count >= MAX_TRAINING_ATTEMPTS,
                    )
                    .values(
                        status=TrainingStatus.FAILED.value,
                        error_message="Maximum training attempts exceeded.",
                        completed_at=cutoff,
                        **_clear_lease_values(),
                    )
                    .returning(CrystalTrainingJob.id)
                )
            )
            .scalars()
            .all()
        )
        recovered += len(failed_queued)
        jobs = list(
            (
                await db.execute(
                    select(CrystalTrainingJob)
                    .where(
                        CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
                        CrystalTrainingJob.status == TrainingStatus.RUNNING.value,
                        CrystalTrainingJob.lease_expires_at.is_not(None),
                        CrystalTrainingJob.lease_expires_at <= cutoff,
                    )
                    .order_by(CrystalTrainingJob.created_at.asc(), CrystalTrainingJob.id.asc())
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for job in jobs:
            job_id = job.id
            attempt_count = job.attempt_count
            predicates = (
                *_same_attempt(
                    job_id,
                    job.lease_owner,
                    attempt_count,
                    now=cutoff,
                    require_live_lease=False,
                ),
                CrystalTrainingJob.lease_expires_at <= cutoff,
            )
            if job.cancel_requested:
                result = await db.execute(
                    update(CrystalTrainingJob)
                    .where(*predicates)
                    .values(
                        status=TrainingStatus.CANCELLED.value,
                        error_message=None,
                        completed_at=cutoff,
                        **_clear_lease_values(),
                    )
                )
            elif attempt_count >= MAX_TRAINING_ATTEMPTS:
                result = await db.execute(
                    update(CrystalTrainingJob)
                    .where(*predicates)
                    .values(
                        status=TrainingStatus.FAILED.value,
                        error_message="Maximum training attempts exceeded.",
                        completed_at=cutoff,
                        **_clear_lease_values(),
                    )
                )
            else:
                result = await db.execute(
                    update(CrystalTrainingJob)
                    .where(*predicates)
                    .values(
                        status=TrainingStatus.QUEUED.value,
                        error_message="Training lease expired.",
                        completed_at=None,
                        **_clear_lease_values(),
                    )
                )
                if cast(CursorResult[Any], result).rowcount == 1:
                    db.add(
                        CrystalTrainingOutbox(
                            event_id=str(uuid4()),
                            job_id=job_id,
                            payload_json={
                                "job_id": job_id,
                                "version": 1,
                                "attempt": attempt_count + 1,
                            },
                        )
                    )
            if cast(CursorResult[Any], result).rowcount == 1:
                recovered += 1

        # A broker can acknowledge a message and then lose it before a worker
        # claims the job. Re-dispatch only stale queued work with no active
        # outbox row; the expected attempt in the new event keeps duplicates
        # harmless if the original broker delivery also arrives.
        await db.flush()
        active_dispatch = (
            select(CrystalTrainingOutbox.job_id)
            .where(
                CrystalTrainingOutbox.workspace_id == CRYSTAL_WORKSPACE_ID,
                CrystalTrainingOutbox.status.in_(["pending", "leased"]),
            )
            .distinct()
            .subquery()
        )
        latest_published = (
            select(
                CrystalTrainingOutbox.job_id,
                func.max(
                    func.coalesce(
                        CrystalTrainingOutbox.published_at,
                        CrystalTrainingOutbox.created_at,
                    )
                ).label("published_at"),
            )
            .where(
                CrystalTrainingOutbox.workspace_id == CRYSTAL_WORKSPACE_ID,
                CrystalTrainingOutbox.status == "published",
            )
            .group_by(CrystalTrainingOutbox.job_id)
            .subquery()
        )
        stale_before = cutoff - timedelta(seconds=OUTBOX_LEASE_SECONDS)
        queued_jobs = list(
            (
                await db.execute(
                    select(CrystalTrainingJob)
                    .outerjoin(
                        active_dispatch,
                        active_dispatch.c.job_id == CrystalTrainingJob.id,
                    )
                    .outerjoin(
                        latest_published,
                        latest_published.c.job_id == CrystalTrainingJob.id,
                    )
                    .where(
                        CrystalTrainingJob.workspace_id == CRYSTAL_WORKSPACE_ID,
                        CrystalTrainingJob.status == TrainingStatus.QUEUED.value,
                        CrystalTrainingJob.cancel_requested.is_(False),
                        CrystalTrainingJob.attempt_count < MAX_TRAINING_ATTEMPTS,
                        active_dispatch.c.job_id.is_(None),
                        func.coalesce(
                            latest_published.c.published_at,
                            CrystalTrainingJob.created_at,
                        )
                        <= stale_before,
                    )
                    .order_by(CrystalTrainingJob.created_at.asc(), CrystalTrainingJob.id.asc())
                    .limit(limit)
                    .with_for_update(of=CrystalTrainingJob, skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for job in queued_jobs:
            db.add(
                CrystalTrainingOutbox(
                    event_id=str(uuid4()),
                    job_id=job.id,
                    payload_json={
                        "job_id": job.id,
                        "version": 1,
                        "attempt": job.attempt_count + 1,
                    },
                )
            )
            recovered += 1
        await db.commit()
        return recovered
    except Exception:
        await db.rollback()
        raise


async def claim_outbox_rows(
    db: AsyncSession,
    *,
    limit: int,
    now: datetime | None = None,
    lease_owner: str | None = None,
) -> list[CrystalTrainingOutbox]:
    """Claim due rows with SKIP LOCKED and return owner-fenced snapshots.

    The claim commits before the caller performs broker I/O. An expired lease
    can be reclaimed, but only the current owner may acknowledge or fail it.
    """
    if limit < 1:
        raise ValueError("Outbox claim limit must be positive.")
    if lease_owner is not None and not lease_owner:
        raise ValueError("An outbox lease owner must not be empty.")
    cutoff = now or datetime.now(UTC)
    owner = lease_owner or str(uuid4())
    lease_deadline = cutoff + timedelta(seconds=OUTBOX_LEASE_SECONDS)
    try:
        rows = list(
            (
                await db.execute(
                    select(CrystalTrainingOutbox)
                    .where(
                        CrystalTrainingOutbox.workspace_id == CRYSTAL_WORKSPACE_ID,
                        CrystalTrainingOutbox.status.in_(["pending", "leased"]),
                        CrystalTrainingOutbox.available_at <= cutoff,
                    )
                    .order_by(
                        CrystalTrainingOutbox.created_at.asc(),
                        CrystalTrainingOutbox.event_id.asc(),
                    )
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            await db.commit()
            return []
        event_ids = [row.event_id for row in rows]
        claimed_rows = list(
            (
                await db.execute(
                    update(CrystalTrainingOutbox)
                    .where(
                        CrystalTrainingOutbox.workspace_id == CRYSTAL_WORKSPACE_ID,
                        CrystalTrainingOutbox.event_id.in_(event_ids),
                        CrystalTrainingOutbox.status.in_(["pending", "leased"]),
                        CrystalTrainingOutbox.available_at <= cutoff,
                    )
                    .values(
                        status="leased",
                        lease_owner=owner,
                        available_at=lease_deadline,
                        last_error=None,
                    )
                    .returning(CrystalTrainingOutbox)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        for row in claimed_rows:
            db.expunge(row)
        await db.commit()
        return sorted(claimed_rows, key=lambda row: (row.created_at, row.event_id))
    except Exception:
        await db.rollback()
        raise


async def mark_outbox_published(
    db: AsyncSession,
    *,
    event_id: str,
    lease_owner: str,
    now: datetime | None = None,
) -> bool:
    """Acknowledge publication only for the current dispatcher lease."""
    cutoff = now or datetime.now(UTC)
    statement = (
        update(CrystalTrainingOutbox)
        .where(
            CrystalTrainingOutbox.workspace_id == CRYSTAL_WORKSPACE_ID,
            CrystalTrainingOutbox.event_id == event_id,
            CrystalTrainingOutbox.status == "leased",
            CrystalTrainingOutbox.lease_owner == lease_owner,
            CrystalTrainingOutbox.available_at > cutoff,
        )
        .values(
            status="published",
            published_at=cutoff,
            available_at=cutoff,
            last_error=None,
            lease_owner=None,
        )
    )
    try:
        result = await db.execute(statement)
        await db.commit()
        return cast(CursorResult[Any], result).rowcount == 1
    except Exception:
        await db.rollback()
        raise


async def mark_outbox_failure(
    db: AsyncSession,
    *,
    event_id: str,
    lease_owner: str,
    now: datetime | None = None,
) -> bool:
    """Requeue a failed broker publication without touching a newer lease."""
    cutoff = now or datetime.now(UTC)
    predicates = (
        CrystalTrainingOutbox.workspace_id == CRYSTAL_WORKSPACE_ID,
        CrystalTrainingOutbox.event_id == event_id,
        CrystalTrainingOutbox.status == "leased",
        CrystalTrainingOutbox.lease_owner == lease_owner,
        CrystalTrainingOutbox.available_at > cutoff,
    )
    try:
        attempts = await db.scalar(select(CrystalTrainingOutbox.attempts).where(*predicates))
        if attempts is None:
            await db.rollback()
            return False
        attempts += 1
        result = await db.execute(
            update(CrystalTrainingOutbox)
            .where(*predicates)
            .values(
                status="pending",
                attempts=attempts,
                available_at=cutoff + timedelta(seconds=min(300, 2 ** min(attempts, 8))),
                published_at=None,
                last_error="Broker publication failed.",
                lease_owner=None,
            )
        )
        if cast(CursorResult[Any], result).rowcount != 1:
            await db.rollback()
            return False
        await db.commit()
        return True
    except Exception:
        await db.rollback()
        raise


async def delete_job(db: AsyncSession, job: CrystalTrainingJob) -> None:
    await db.delete(job)
    await db.flush()
