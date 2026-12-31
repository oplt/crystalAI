"""Celery tasks for the retained Crystal operational module."""

import logging

from backend.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="backend.workers.tasks.run_inspection_task")
def run_inspection_task(*, inspection_id: str) -> None:
    from backend.workers.crystal.batch_inference import execute_inspection_sync  # noqa: PLC0415

    execute_inspection_sync(inspection_id=inspection_id)


@celery_app.task(name="backend.workers.tasks.run_crystal_training_task")
def run_crystal_training_task(
    *, job_id: str, event_id: str | None = None, attempt: int | None = None
) -> None:
    """Execute one fenced generation; event_id correlates duplicate broker deliveries."""
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.training import service  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    logger.info(
        "Training task received job_id=%s attempt=%s",
        job_id,
        attempt,
        extra={"event": "training_task_received", "job_id": job_id, "attempt": attempt},
    )

    async def execute() -> None:
        async with SessionLocal() as db:
            await service.execute_job(db, job_id=job_id, expected_attempt=attempt)

    del event_id
    run_async_in_sync_context(execute())


@celery_app.task(name="backend.workers.tasks.provision_kaggle_training_task")
def provision_kaggle_training_task(
    *, job_id: str, event_id: str | None = None, attempt: int | None = None
) -> None:
    """Provision Kaggle dataset and kernel for a training job (Phase 4)."""
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.training import service  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    logger.info(
        "Kaggle provisioning task received job_id=%s attempt=%s",
        job_id,
        attempt,
        extra={"event": "kaggle_provisioning_task_received", "job_id": job_id, "attempt": attempt},
    )

    async def execute() -> None:
        async with SessionLocal() as db:
            await service.provision_kaggle_job(
                db, job_id=job_id, expected_attempt=attempt
            )

    del event_id
    run_async_in_sync_context(execute())


@celery_app.task(name="backend.workers.tasks.convert_crystal_model_checkpoint_task")
def convert_crystal_model_checkpoint_task(*, version_id: str) -> None:
    """Convert one staged Ultralytics checkpoint into the registered ONNX artifact."""
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.model_registry import service  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    async def execute() -> None:
        async with SessionLocal() as db:
            await service.convert_model_version(db, version_id=version_id)

    run_async_in_sync_context(execute())


@celery_app.task(name="backend.workers.tasks.run_crystal_evaluation_task")
def run_crystal_evaluation_task(
    *,
    model_version_id: str,
    link_payload: dict,
    inputs: dict,
    policy_payload: dict | None = None,
    evidence_kind: str = "held_out_evaluation",
) -> dict:
    """Run one artifact-linked evaluation and persist its promotion evidence."""
    from backend.workers.crystal.evaluation import (  # noqa: PLC0415
        execute_and_persist_evaluation_job,
    )

    return execute_and_persist_evaluation_job(
        model_version_id=model_version_id,
        link_payload=link_payload,
        inputs=inputs,
        policy_payload=policy_payload,
        evidence_kind=evidence_kind,
    )


@celery_app.task(name="backend.workers.tasks.recover_crystal_inspections_task")
def recover_crystal_inspections_task(*, limit: int = 100) -> int:
    from backend.workers.crystal.batch_inference import recover_inspections_sync  # noqa: PLC0415

    return recover_inspections_sync(limit=limit)


@celery_app.task(name="backend.workers.tasks.dispatch_crystal_inspection_outbox_task")
def dispatch_crystal_inspection_outbox_task(*, limit: int = 100) -> int:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.inspections.service import InspectionService  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    async def dispatch() -> int:
        async with SessionLocal() as db:
            return await InspectionService(db).dispatch_inspection_outbox(limit=limit)

    return run_async_in_sync_context(dispatch())


@celery_app.task(name="backend.workers.tasks.recover_crystal_training_task")
def recover_crystal_training_task(*, limit: int = 100) -> int:
    """Recover a bounded batch of expired leases and bound retry generations."""
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.training import service  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    async def recover() -> int:
        async with SessionLocal() as db:
            return await service.recover_stale_jobs(db, limit=limit)

    return run_async_in_sync_context(recover())


@celery_app.task(name="backend.workers.tasks.dispatch_crystal_training_outbox_task")
def dispatch_crystal_training_outbox_task(*, limit: int = 100) -> int:
    """Claim and durably republish training events until broker acknowledgement."""
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.training import service  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    async def dispatch() -> int:
        async with SessionLocal() as db:
            def _publisher(**kwargs):
                action = kwargs.pop("action", None)
                if action == "kaggle_provision":
                    return provision_kaggle_training_task.apply_async(  # type: ignore[attr-defined]
                        kwargs=kwargs,
                        task_id=kwargs["event_id"],
                    )
                return run_crystal_training_task.apply_async(  # type: ignore[attr-defined]
                    kwargs=kwargs,
                    task_id=kwargs["event_id"],
                )

            published = await service.dispatch_training_outbox(
                db,
                publisher=_publisher,
                limit=limit,
            )
        if published:
            logger.info(
                "Training outbox dispatched events=%d",
                published,
                extra={"event": "training_outbox_dispatched"},
            )
        return published

    return run_async_in_sync_context(dispatch())
