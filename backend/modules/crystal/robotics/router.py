"""HTTP routes for workspace-scoped simulation robotics jobs."""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.crystal.robotics import service
from backend.modules.crystal.robotics.schemas import (
    RoboticsConfigurationCreate,
    RoboticsConfigurationRead,
    RoboticsJobCreate,
    RoboticsJobRead,
    RoboticsJobResultSubmit,
    RoboticsJobTransition,
    RoboticsResultRead,
)
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/robotics/configurations", response_model=list[RoboticsConfigurationRead])
async def list_configurations(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[RoboticsConfigurationRead]:
    return await service.list_configurations(
        db,
        user_id=current_user.id,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/robotics/configurations",
    response_model=RoboticsConfigurationRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_configuration(
    payload: RoboticsConfigurationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsConfigurationRead:
    return await service.create_configuration(db, user_id=current_user.id, payload=payload)


@router.get(
    "/robotics/configurations/{configuration_id}",
    response_model=RoboticsConfigurationRead,
)
async def get_configuration(
    configuration_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsConfigurationRead:
    return await service.get_configuration(
        db,
        user_id=current_user.id,
        configuration_id=configuration_id,
    )


@router.get("/robotics/jobs", response_model=list[RoboticsJobRead])
async def list_jobs(
    job_status: str | None = Query(
        default=None,
        alias="status",
        pattern=(
            "^(queued|claimed|observing|estimating_pose|planning|executing|verifying|"
            "cancel_requested|cancelled|succeeded|completed|failed)$"
        ),
    ),
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[RoboticsJobRead]:
    return await service.list_jobs(
        db,
        user_id=current_user.id,
        job_status=job_status,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/robotics/jobs",
    response_model=RoboticsJobRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_job(
    payload: RoboticsJobCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsJobRead:
    return await service.create_job(db, user_id=current_user.id, payload=payload)


@router.post("/robotics/jobs/{job_id}/claim", response_model=RoboticsJobRead)
async def claim_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsJobRead:
    return await service.claim_job(db, user_id=current_user.id, job_id=job_id)


@router.get("/robotics/jobs/{job_id}", response_model=RoboticsJobRead)
async def get_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsJobRead:
    return await service.get_job(db, user_id=current_user.id, job_id=job_id)


@router.post(
    "/robotics/jobs/{job_id}/transition",
    response_model=RoboticsJobRead,
)
async def transition_job(
    job_id: str,
    payload: RoboticsJobTransition,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsJobRead:
    return await service.transition_job(
        db,
        user_id=current_user.id,
        job_id=job_id,
        payload=payload,
    )


@router.post(
    "/robotics/jobs/{job_id}/cancel",
    response_model=RoboticsJobRead,
)
async def cancel_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsJobRead:
    return await service.cancel_job(db, user_id=current_user.id, job_id=job_id)


@router.post(
    "/robotics/jobs/{job_id}/result",
    response_model=RoboticsResultRead,
    status_code=status.HTTP_201_CREATED,
)
async def submit_result(
    job_id: str,
    payload: RoboticsJobResultSubmit,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsResultRead:
    return await service.submit_result(db, user_id=current_user.id, job_id=job_id, payload=payload)


@router.get("/robotics/jobs/{job_id}/result", response_model=RoboticsResultRead)
async def get_job_result(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsResultRead:
    return await service.get_job_result(db, user_id=current_user.id, job_id=job_id)


@router.get("/robotics/results/{result_id}", response_model=RoboticsResultRead)
async def get_result(
    result_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RoboticsResultRead:
    return await service.get_result(db, user_id=current_user.id, result_id=result_id)
