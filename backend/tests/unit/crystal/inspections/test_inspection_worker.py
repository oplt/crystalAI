"""Dedicated queue and retry-dispatch contracts for Crystal inspections."""

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from backend.core.config import settings
from backend.core.db import session as db_session
from backend.modules.crystal.inspections import service as inspection_service
from backend.workers import async_dispatch, tasks
from backend.workers.celery_app import celery_app
from backend.workers.crystal import batch_inference
from backend.workers.run_worker import worker_profiles


def test_queue_inspection_uses_dedicated_queue(monkeypatch) -> None:
    task = object()
    dispatch = AsyncMock()
    monkeypatch.setattr(batch_inference, "resolve_celery_task", lambda _name: task)
    monkeypatch.setattr(batch_inference, "dispatch_background_job", dispatch)
    monkeypatch.setattr(batch_inference.settings, "CELERY_CRYSTAL_INFERENCE_QUEUE", "crystal-test")

    asyncio.run(batch_inference.queue_inspection(inspection_id="inspection-1", countdown=2.5))

    dispatch.assert_awaited_once()
    values = dispatch.await_args.kwargs
    assert values["celery_task"] is task
    assert values["celery_kwargs"] == {"inspection_id": "inspection-1"}
    assert values["queue"] == "crystal-test"
    assert values["countdown"] == 2.5


def test_sync_execution_requeues_retry_with_service_delay(monkeypatch) -> None:
    class _SessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return False

    class _FakeService:
        def __init__(self, _db):
            pass

        async def execute_inspection(self, _inspection_id: str):
            return SimpleNamespace(retry_delay_seconds=2.0)

    queue = AsyncMock()
    monkeypatch.setattr(db_session, "SessionLocal", _SessionCtx)
    monkeypatch.setattr(inspection_service, "InspectionService", _FakeService)
    monkeypatch.setattr(batch_inference, "run_async_in_sync_context", asyncio.run)
    monkeypatch.setattr(batch_inference, "queue_inspection", queue)

    batch_inference.execute_inspection_sync(inspection_id="inspection-1")

    queue.assert_awaited_once_with(inspection_id="inspection-1", countdown=2.0)


def test_dispatch_forwards_countdown_to_celery(monkeypatch) -> None:
    task = Mock()
    task.apply_async.return_value = SimpleNamespace(id="task-1")
    monkeypatch.setattr(async_dispatch.settings, "CELERY_TASK_ALWAYS_EAGER", False)

    async_dispatch.dispatch_background_sync_job(
        target=lambda: None,
        kwargs={},
        celery_task=task,
        celery_kwargs={},
        queue="crystal-test",
        job_name="crystal-inspection",
        countdown=2.5,
    )

    assert task.apply_async.call_args.kwargs["countdown"] == 2.5


def test_eager_dispatch_honors_countdown(monkeypatch) -> None:
    class ImmediateFuture:
        def add_done_callback(self, callback) -> None:
            callback(self)

    class ImmediateExecutor:
        def submit(self, target, **kwargs):
            target(**kwargs)
            return ImmediateFuture()

    class Slots:
        def acquire(self, blocking=False) -> bool:
            del blocking
            return True

        def release(self) -> None:
            return None

    sleep = Mock()
    target = Mock()
    monkeypatch.setattr(async_dispatch.settings, "CELERY_TASK_ALWAYS_EAGER", True)
    monkeypatch.setattr(
        async_dispatch, "_eager_executor_for_settings", lambda: (ImmediateExecutor(), Slots())
    )
    monkeypatch.setattr(async_dispatch, "sleep", sleep)

    async_dispatch.dispatch_background_sync_job(
        target=target,
        kwargs={},
        celery_task=None,
        celery_kwargs={},
        queue="crystal-test",
        job_name="crystal-inspection",
        countdown=2.5,
    )

    sleep.assert_called_once_with(2.5)
    target.assert_called_once_with()


def test_crystal_worker_profile_consumes_inspection_queue() -> None:
    assert worker_profiles()["crystal-inference"] == (settings.CELERY_CRYSTAL_INFERENCE_QUEUE,)


def test_queue_inspection_is_async() -> None:
    assert inspect.iscoroutinefunction(batch_inference.queue_inspection)


def test_queue_inspection_signals_crystal_worker(monkeypatch) -> None:
    task = object()
    dispatch = AsyncMock()
    signal = AsyncMock()
    monkeypatch.setattr(batch_inference, "resolve_celery_task", lambda _name: task)
    monkeypatch.setattr(batch_inference, "dispatch_background_job", dispatch)
    monkeypatch.setattr(batch_inference.settings, "CELERY_TASK_ALWAYS_EAGER", False)
    monkeypatch.setattr(
        "backend.workers.dev_worker_supervisor.signal_worker_start",
        signal,
    )

    asyncio.run(batch_inference.queue_inspection(inspection_id="inspection-1"))

    dispatch.assert_awaited_once()
    signal.assert_awaited_once_with("crystal-inference")


def test_crystal_recovery_task_is_registered_and_scheduled() -> None:
    assert hasattr(tasks, "recover_crystal_inspections_task")
    assert "recover-crystal-inspections" in celery_app.conf.beat_schedule
