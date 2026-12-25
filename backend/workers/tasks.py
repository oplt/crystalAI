"""Celery tasks for the retained Crystal operational module."""

from backend.workers.celery_app import celery_app


@celery_app.task(name="backend.workers.tasks.run_inspection_task")
def run_inspection_task(*, inspection_id: str) -> None:
    from backend.workers.crystal.batch_inference import execute_inspection_sync  # noqa: PLC0415

    execute_inspection_sync(inspection_id=inspection_id)


@celery_app.task(name="backend.workers.tasks.run_crystal_training_task")
def run_crystal_training_task(*, job_id: str) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.training import service  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    async def execute() -> None:
        async with SessionLocal() as db:
            await service.execute_job(db, job_id=job_id)

    run_async_in_sync_context(execute())


@celery_app.task(name="backend.workers.tasks.recover_crystal_inspections_task")
def recover_crystal_inspections_task(*, limit: int = 100) -> int:
    from backend.workers.crystal.batch_inference import recover_inspections_sync  # noqa: PLC0415

    return recover_inspections_sync(limit=limit)
