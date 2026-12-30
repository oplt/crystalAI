"""Celery delivery safeguards for fenced training and inspection work.

Late acknowledgements and the broker visibility timeout let a crashed worker's
message be redelivered. Training consumers additionally fence the attempt in
the payload, while the maintenance outbox dispatcher owns short DB leases.
"""

from celery import Celery

from backend.core.config import settings
from backend.core.observability.logging import setup_logging

setup_logging()

celery_app = Celery(
    "crystalai",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["backend.workers.tasks"],
)

celery_app.conf.update(
    task_default_queue=settings.CELERY_TASK_DEFAULT_QUEUE,
    task_routes={
        "backend.workers.tasks.run_inspection_task": {
            "queue": settings.CELERY_CRYSTAL_INFERENCE_QUEUE
        },
        "backend.workers.tasks.run_crystal_training_task": {
            "queue": settings.CELERY_AI_BATCH_QUEUE
        },
        "backend.workers.tasks.convert_crystal_model_checkpoint_task": {
            "queue": settings.CELERY_AI_BATCH_QUEUE
        },
        "backend.workers.tasks.run_crystal_evaluation_task": {
            "queue": settings.CELERY_AI_BATCH_QUEUE
        },
        "backend.workers.tasks.dispatch_crystal_inspection_outbox_task": {
            "queue": settings.CELERY_MAINTENANCE_QUEUE
        },
        "backend.workers.tasks.dispatch_crystal_training_outbox_task": {
            "queue": settings.CELERY_MAINTENANCE_QUEUE
        },
        "backend.workers.tasks.recover_*": {"queue": settings.CELERY_MAINTENANCE_QUEUE},
    },
    beat_schedule={
        "recover-crystal-inspections": {
            "task": "backend.workers.tasks.recover_crystal_inspections_task",
            "schedule": settings.CRYSTAL_INSPECTION_RECOVERY_INTERVAL_SECONDS,
            "kwargs": {"limit": 100},
        },
        "dispatch-crystal-inspection-outbox": {
            "task": "backend.workers.tasks.dispatch_crystal_inspection_outbox_task",
            "schedule": 5.0,
            "kwargs": {"limit": 100},
        },
        "recover-crystal-training": {
            "task": "backend.workers.tasks.recover_crystal_training_task",
            "schedule": 30.0,
            "kwargs": {"limit": 100},
        },
        "dispatch-crystal-training-outbox": {
            "task": "backend.workers.tasks.dispatch_crystal_training_outbox_task",
            "schedule": 5.0,
            "kwargs": {"limit": 100},
        },
    },
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    result_expires=settings.CELERY_RESULT_EXPIRES_SECONDS,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=5,
    task_publish_retry=True,
    task_publish_retry_policy={
        "max_retries": 2,
        "interval_start": 0,
        "interval_step": 0.2,
        "interval_max": 0.5,
    },
    task_track_started=True,
    worker_send_task_events=settings.CELERY_TASK_EVENTS_ENABLED,
    task_send_sent_event=settings.CELERY_TASK_EVENTS_ENABLED,
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=settings.CELERY_TASK_TIME_LIMIT_SECONDS,
    task_soft_time_limit=settings.CELERY_TASK_SOFT_TIME_LIMIT_SECONDS,
    broker_transport_options={
        "global_keyprefix": settings.CELERY_BROKER_KEY_PREFIX,
        "socket_connect_timeout": 5,
        "socket_timeout": 5,
        "retry_on_timeout": False,
        "visibility_timeout": settings.CELERY_BROKER_VISIBILITY_TIMEOUT_SECONDS,
    },
    result_backend_transport_options={"global_keyprefix": settings.CELERY_BROKER_KEY_PREFIX},
    timezone="UTC",
    enable_utc=True,
)

import backend.workers.logging_hooks  # noqa: F401,E402 — register Celery signal handlers
