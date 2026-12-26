"""HTTP routes for versioned calibration records."""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal.calibration import service
from backend.modules.crystal.calibration.schemas import (
    CalibrationApproval,
    CalibrationCreate,
    CalibrationRead,
)
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/calibrations", response_model=list[CalibrationRead])
async def list_calibrations(
    station_id: str | None = Query(default=None, max_length=36),
    camera_id: str | None = Query(default=None, max_length=36),
    lens_id: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=100, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[CalibrationRead]:
    entities = await service.list_calibrations(
        db,
        user_id=current_user.id,
        station_id=station_id,
        camera_id=camera_id,
        lens_id=lens_id,
        limit=limit,
    )
    return [CalibrationRead.model_validate(entity) for entity in entities]


@router.post(
    "/calibrations",
    response_model=CalibrationRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_calibration(
    payload: CalibrationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CalibrationRead:
    entity = await service.create_calibration(db, user_id=current_user.id, payload=payload)
    return CalibrationRead.model_validate(entity)


@router.get("/calibrations/{calibration_id}", response_model=CalibrationRead)
async def get_calibration(
    calibration_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CalibrationRead:
    entity = await service.get_calibration(
        db, user_id=current_user.id, calibration_id=calibration_id
    )
    return CalibrationRead.model_validate(entity)


@router.post("/calibrations/{calibration_id}/review", response_model=CalibrationRead)
async def review_calibration(
    calibration_id: str,
    payload: CalibrationApproval,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CalibrationRead:
    entity = await service.review_calibration(
        db,
        user_id=current_user.id,
        calibration_id=calibration_id,
        payload=payload,
    )
    return CalibrationRead.model_validate(entity)
