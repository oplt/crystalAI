from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.crystal.training import service
from backend.modules.crystal.training.schemas import TrainingJobCreate, TrainingJobResponse
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/training/jobs", response_model=list[TrainingJobResponse])
async def list_jobs(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        TrainingJobResponse.model_validate(x)
        for x in await service.list_jobs(db, user_id=current_user.id)
    ]


@router.post(
    "/training/jobs", response_model=TrainingJobResponse, status_code=status.HTTP_202_ACCEPTED
)
async def create_job(
    payload: TrainingJobCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    config = {
        "epochs": payload.epochs,
        "batch_size": payload.batch_size,
        "image_size": payload.image_size,
        "learning_rate": payload.learning_rate,
        "seed": payload.seed,
        **payload.config,
    }
    entity = await service.create_job(
        db,
        user_id=current_user.id,
        dataset_version_id=payload.dataset_version_id,
        model_id=payload.model_id,
        name=payload.name,
        provider=payload.provider,
        config=config,
        idempotency_key=payload.idempotency_key,
        seed=payload.seed,
        timeout_seconds=payload.timeout_seconds,
        max_items=payload.max_items,
    )
    return TrainingJobResponse.model_validate(entity)


@router.get("/training/jobs/{job_id}", response_model=TrainingJobResponse)
async def get_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return TrainingJobResponse.model_validate(
        await service.get_job(db, user_id=current_user.id, job_id=job_id)
    )


@router.get("/training/jobs/{job_id}/export")
async def export_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.get_job(db, user_id=current_user.id, job_id=job_id)
    return {
        "job_id": entity.id,
        "dataset_version_id": entity.dataset_version_id,
        "portable_export": entity.portable_export_json,
        "metrics": entity.metrics_json,
    }


@router.post("/training/jobs/{job_id}/cancel", response_model=TrainingJobResponse)
async def cancel_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return TrainingJobResponse.model_validate(
        await service.cancel_job(db, user_id=current_user.id, job_id=job_id)
    )
