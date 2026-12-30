import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from time import perf_counter

from fastapi import FastAPI

from backend.core.cache import ping_redis, redis_client
from backend.core.config import settings
from backend.core.db.session import engine
from backend.core.storage import object_storage
from backend.workers.async_dispatch import (
    log_eager_mode_startup_warning,
    shutdown_background_runtime,
)

logger = logging.getLogger("backend.startup")
_STARTUP_CHECK_TIMEOUT_SECONDS = 10.0


async def _verify_storage_at_startup() -> None:
    if not settings.STORAGE_BUCKET:
        return
    try:
        async with asyncio.timeout(_STARTUP_CHECK_TIMEOUT_SECONDS):
            await object_storage.ensure_bucket()
    except Exception:
        if settings.STORAGE_REQUIRED:
            raise
        logger.warning("Optional object storage unavailable at startup")


async def _apply_database_settings_at_startup() -> None:
    """Overlay app_settings rows onto the settings singleton.

    Database values take precedence over environment variables for known
    settings keys. If loading or validation fails, environment values are kept.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from backend.core.config import Settings  # noqa: PLC0415
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.admin.settings.models import AppSetting  # noqa: PLC0415

    try:
        async with SessionLocal() as db:
            rows = list((await db.scalars(select(AppSetting))).all())
    except Exception:
        logger.warning("Unable to load database settings; using environment values")
        return
    if not rows:
        return
    merged = settings.model_dump()
    overridden: list[str] = []
    for row in rows:
        if row.key in merged:
            merged[row.key] = row.value
            overridden.append(row.key)
    if not overridden:
        return
    try:
        validated = Settings.model_validate(merged)
    except Exception:
        logger.exception("Invalid database settings; keeping environment values")
        return
    for key in overridden:
        setattr(settings, key, getattr(validated, key))
    logger.info("Applied database settings keys=%s", sorted(overridden))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stage = "startup"
    started = perf_counter()
    logger.info(
        "Application startup app=%s env=%s log_level=%s",
        settings.APP_NAME,
        settings.APP_ENV,
        settings.LOG_LEVEL.upper(),
        extra={"event": "application_starting", "operation": stage, "outcome": "started"},
    )
    try:
        async with AsyncExitStack() as resources:
            resources.push_async_callback(engine.dispose)
            resources.push_async_callback(redis_client.aclose)
            from backend.core.observability.service import close_observability_http_client  # noqa: PLC0415

            resources.push_async_callback(close_observability_http_client)
            resources.push_async_callback(asyncio.to_thread, shutdown_background_runtime)

            await _apply_database_settings_at_startup()
            log_eager_mode_startup_warning()
            logger.info(
                "Background execution mode=%s",
                "eager" if settings.CELERY_TASK_ALWAYS_EAGER else "celery",
            )
            if settings.AI_MCP_ENABLED:
                from backend.modules.mcp.registry import validate_configuration  # noqa: PLC0415 - mcp-gated

                validate_configuration()
            await _verify_storage_at_startup()
            async with asyncio.timeout(_STARTUP_CHECK_TIMEOUT_SECONDS):
                await ping_redis()
            logger.info("Redis connection established")
            logger.info(
                "Application startup complete",
                extra={
                    "event": "application_ready",
                    "operation": stage,
                    "outcome": "success",
                    "duration_ms": round((perf_counter() - started) * 1000, 2),
                },
            )
            try:
                yield
            finally:
                stage = "shutdown"
                started = perf_counter()
                logger.info(
                    "Application shutdown started",
                    extra={
                        "event": "application_stopping",
                        "operation": stage,
                        "outcome": "started",
                    },
                )
        logger.info(
            "Application shutdown complete",
            extra={
                "event": "application_stopped",
                "operation": stage,
                "outcome": "success",
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            },
        )
    except Exception:
        logger.exception(
            "application_lifecycle_failed",
            extra={
                "event": "application_lifecycle_failed",
                "operation": stage,
                "outcome": "failure",
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            },
        )
        raise
