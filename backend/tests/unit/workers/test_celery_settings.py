"""Celery task deadlines must allow broker redelivery after worker loss."""

import pytest
from backend.core.config import Settings, settings
from backend.workers.celery_app import celery_app
from backend.workers.run_worker import worker_profiles, worker_queues
from pydantic import ValidationError


def test_celery_timeouts_must_be_ordered():
    with pytest.raises(ValidationError, match="soft timeout < hard timeout"):
        Settings(
            CELERY_TASK_SOFT_TIME_LIMIT_SECONDS=120,
            CELERY_TASK_TIME_LIMIT_SECONDS=60,
            CELERY_BROKER_VISIBILITY_TIMEOUT_SECONDS=300,
        )


def test_worker_profiles_match_active_queues_and_route_crystal_jobs():
    profiles = worker_profiles()
    assert profiles == {
        "general": (settings.CELERY_TASK_DEFAULT_QUEUE, settings.CELERY_EMAIL_QUEUE),
        "maintenance": (settings.CELERY_MAINTENANCE_QUEUE,),
        "ai-batch": (settings.CELERY_AI_BATCH_QUEUE,),
        "crystal-inference": (settings.CELERY_CRYSTAL_INFERENCE_QUEUE,),
    }
    routes = celery_app.conf.task_routes
    assert routes["backend.workers.tasks.run_crystal_training_task"] == {
        "queue": settings.CELERY_AI_BATCH_QUEUE
    }
    assert settings.CELERY_AI_BATCH_QUEUE in worker_queues("ai-batch")
    assert routes["backend.workers.tasks.dispatch_crystal_training_outbox_task"] == {
        "queue": settings.CELERY_MAINTENANCE_QUEUE
    }
    assert settings.CELERY_MAINTENANCE_QUEUE in worker_queues("maintenance")
    assert routes["backend.workers.tasks.run_inspection_task"] == {
        "queue": settings.CELERY_CRYSTAL_INFERENCE_QUEUE
    }
    assert settings.CELERY_CRYSTAL_INFERENCE_QUEUE in worker_queues("crystal-inference")
