"""Celery entry points for asynchronous Crystal inspection execution."""

import asyncio
import logging
from typing import Any

from backend.core.config import settings
from backend.modules.crystal.inspections.schemas import RuntimeInferenceResponse
from backend.workers.async_dispatch import (
    dispatch_background_job,
    resolve_celery_task,
    run_async_in_sync_context,
)

logger = logging.getLogger(__name__)


def execute_runtime_inference(request: Any) -> RuntimeInferenceResponse:
    """Legacy unsupported-runtime result retained for old callers."""
    return RuntimeInferenceResponse(
        inspection_id=request.inspection_id,
        decision="ERROR",
        error_message="Crystal runtime endpoint is not configured.",
    )


def execute_inspection_sync(*, inspection_id: str) -> Any:
    """Execute one inspection and requeue retryable outcomes with backoff."""

    async def _run() -> Any:
        from backend.core.db.session import SessionLocal  # noqa: PLC0415
        from backend.modules.crystal.inspections.service import InspectionService  # noqa: PLC0415

        async with SessionLocal() as db:
            return await InspectionService(db).execute_inspection(inspection_id)

    outcome = run_async_in_sync_context(_run())
    if outcome.retry_delay_seconds is not None:
        asyncio.run(
            queue_inspection(
                inspection_id=inspection_id,
                countdown=outcome.retry_delay_seconds,
            )
        )
    return outcome


async def recover_inspections(*, limit: int = 100) -> int:
    """Recover durable inspection rows using the worker database session."""
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.inspections.service import InspectionService  # noqa: PLC0415

    async with SessionLocal() as db:
        return await InspectionService(db).recover_inspections(limit=limit)


def recover_inspections_sync(*, limit: int = 100) -> int:
    return run_async_in_sync_context(recover_inspections(limit=limit))


async def queue_inspection(*, inspection_id: str, countdown: float | None = None) -> None:
    """Publish an inspection to the dedicated Crystal inference queue."""
    payload = {"inspection_id": inspection_id}
    celery_task = resolve_celery_task("run_inspection_task")
    await dispatch_background_job(
        target=execute_inspection_sync,
        kwargs=payload,
        celery_task=celery_task,
        celery_kwargs=payload,
        queue=settings.CELERY_CRYSTAL_INFERENCE_QUEUE,
        job_name="crystal-inspection",
        countdown=countdown,
    )
    if not settings.CELERY_TASK_ALWAYS_EAGER:
        from backend.workers.dev_worker_supervisor import signal_worker_start  # noqa: PLC0415

        await signal_worker_start("crystal-inference")
    logger.info("Queued Crystal inspection %s", inspection_id)


def run_inspection_task(*, inspection_id: str) -> Any:
    """Compatibility wrapper; the registered Celery task lives in workers.tasks."""
    return execute_inspection_sync(inspection_id=inspection_id)
