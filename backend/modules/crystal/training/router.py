from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal.training import service
from backend.modules.crystal.training.schemas import TrainingJobCreate, TrainingJobResponse
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/training/jobs", response_model=list[TrainingJobResponse])
async def list_jobs(
    project_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        TrainingJobResponse.model_validate(x)
        for x in await service.list_jobs(db, user_id=current_user.id, project_id=project_id)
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
        project_id=payload.project_id,
        dataset_version_id=payload.dataset_version_id,
        model_id=payload.model_id,
        name=payload.name,
        provider=payload.provider,
        config=config,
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
