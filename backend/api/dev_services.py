from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit.request_logging import log_request_audit_event
from backend.core.cache import get_redis_client
from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.core.dev_services import (
    ALLOWED_SERVICES,
    COMMAND_CHANNEL,
    STATUS_PREFIX,
    WORKER_COMMAND_CHANNEL,
)
from backend.modules.admin.dependencies import get_admin_user
from backend.modules.identity.public import Principal

router = APIRouter()

ServiceStatus = Literal["stopped", "starting", "healthy", "stopping", "error"]


class DevServiceStatus(BaseModel):
    service: str
    status: ServiceStatus


class DevServiceList(BaseModel):
    services: list[DevServiceStatus]


WORKER_PROFILES = ("general", "maintenance", "ai-batch", "crystal-inference")


class DevWorkerStatus(BaseModel):
    profile: str
    status: Literal["stopped", "starting", "healthy", "error"]
    queue_depth: int


class DevWorkerList(BaseModel):
    workers: list[DevWorkerStatus]


def require_dev_services() -> None:
    env = settings.APP_ENV.lower()
    if env not in {"dev", "development", "local"} or not settings.DEV_SERVICES_ENABLED:
        raise HTTPException(status_code=404, detail="Development services unavailable")


async def get_service_status(service: str) -> ServiceStatus:
    if service not in ALLOWED_SERVICES:
        raise HTTPException(status_code=404, detail="Service not found")
    client = get_redis_client()
    payload = await client.get(f"{STATUS_PREFIX}{service}")
    if payload:
        try:
            status = json.loads(payload).get("status")
            if status in {"stopped", "starting", "healthy", "stopping", "error"}:
                return status
        except (json.JSONDecodeError, AttributeError, TypeError):
            pass
    return "stopped"


def _worker_queues(profile: str) -> tuple[str, ...]:
    groups = {
        "general": (settings.CELERY_TASK_DEFAULT_QUEUE, settings.CELERY_EMAIL_QUEUE),
        "maintenance": (settings.CELERY_MAINTENANCE_QUEUE,),
        "ai-batch": (settings.CELERY_AI_BATCH_QUEUE,),
        "crystal-inference": (settings.CELERY_CRYSTAL_INFERENCE_QUEUE,),
    }
    return groups[profile]


async def get_worker_status(profile: str) -> DevWorkerStatus:
    if profile not in WORKER_PROFILES:
        raise HTTPException(status_code=404, detail="Worker profile not found")
    client = get_redis_client()
    queues = _worker_queues(profile)
    depths = client.pipeline(transaction=False)
    for queue in queues:
        depths.llen(queue)
    queue_depth_results = await depths.execute()
    queue_depth = sum(int(depth) for depth in queue_depth_results)
    healthy = False
    async for key in client.scan_iter(match="ga:worker:health:*"):
        payload = await client.get(key)
        if payload:
            try:
                heartbeat_queues = set(json.loads(payload).get("queues", ()) or ())
                if heartbeat_queues.intersection(queues):
                    healthy = True
                    break
            except (json.JSONDecodeError, AttributeError, TypeError):
                continue
    status: Literal["stopped", "starting", "healthy", "error"]
    status = "healthy" if healthy else ("starting" if queue_depth > 0 else "stopped")
    return DevWorkerStatus(profile=profile, status=status, queue_depth=queue_depth)


@router.get("/workers", response_model=DevWorkerList)
async def list_dev_workers(
    _: Principal = Depends(get_admin_user),
    __: None = Depends(require_dev_services),
) -> DevWorkerList:
    del _, __
    return DevWorkerList(workers=[await get_worker_status(profile) for profile in WORKER_PROFILES])


@router.post("/workers/{profile}/{action}", response_model=DevWorkerStatus)
async def manage_dev_worker(
    request: Request,
    profile: str,
    action: str,
    db: AsyncSession = Depends(get_db),
    admin: Principal = Depends(get_admin_user),
    _: None = Depends(require_dev_services),
) -> DevWorkerStatus:
    del _
    if profile not in WORKER_PROFILES:
        raise HTTPException(status_code=404, detail="Worker profile not found")
    if action not in {"start", "stop"}:
        raise HTTPException(status_code=404, detail="Worker action not found")
    client = get_redis_client()
    await client.publish(
        WORKER_COMMAND_CHANNEL,
        json.dumps({"profile": profile, "action": action}),
    )
    await log_request_audit_event(
        db,
        request,
        action=f"dev.worker.{action}",
        actor_user_id=admin.id,
        resource_type="development-worker",
        resource_id=profile,
        metadata={"action": action},
    )
    await db.commit()
    status = await get_worker_status(profile)
    if action == "start" and status.status == "stopped":
        status.status = "starting"
    if action == "stop":
        status.status = "stopped"
    return status


@router.get("/services", response_model=DevServiceList)
async def list_dev_services(
    _: Principal = Depends(get_admin_user),
    __: None = Depends(require_dev_services),
) -> DevServiceList:
    del _
    return DevServiceList(
        services=[
            DevServiceStatus(service=service, status=await get_service_status(service))
            for service in sorted(ALLOWED_SERVICES)
        ]
    )


async def manage_service(
    request: Request,
    service: str,
    action: str,
    db: AsyncSession,
    admin: Principal,
) -> DevServiceStatus:
    if service not in ALLOWED_SERVICES:
        raise HTTPException(status_code=404, detail="Service not found")
    status = "starting" if action == "start" else "stopping"
    client = get_redis_client()
    await client.publish(
        COMMAND_CHANNEL,
        json.dumps({"service": service, "action": action}),
    )
    await client.set(f"{STATUS_PREFIX}{service}", json.dumps({"status": status}), ex=300)
    await log_request_audit_event(
        db,
        request,
        action=f"dev.service.{action}",
        actor_user_id=admin.id,
        resource_type="development-service",
        resource_id=service,
        metadata={"status": status},
    )
    await db.commit()
    return DevServiceStatus(service=service, status=status)


@router.post("/services/{service}/start", response_model=DevServiceStatus)
async def start_dev_service(
    request: Request,
    service: str,
    db: AsyncSession = Depends(get_db),
    admin: Principal = Depends(get_admin_user),
    _: None = Depends(require_dev_services),
) -> DevServiceStatus:
    del _
    return await manage_service(request, service, "start", db, admin)


@router.post("/services/{service}/stop", response_model=DevServiceStatus)
async def stop_dev_service(
    request: Request,
    service: str,
    db: AsyncSession = Depends(get_db),
    admin: Principal = Depends(get_admin_user),
    _: None = Depends(require_dev_services),
) -> DevServiceStatus:
    del _
    return await manage_service(request, service, "stop", db, admin)
