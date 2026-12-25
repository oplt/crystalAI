from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal.stations import service
from backend.modules.crystal.stations.schemas import StationCreate, StationResponse, StationUpdate
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/stations", response_model=list[StationResponse])
async def list_stations(
    project_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        StationResponse.model_validate(x)
        for x in await service.list_stations(db, user_id=current_user.id, project_id=project_id)
    ]


@router.post("/stations", response_model=StationResponse, status_code=status.HTTP_201_CREATED)
async def create_station(
    payload: StationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.create_station(
        db,
        user_id=current_user.id,
        project_id=payload.project_id,
        name=payload.name,
        description=payload.description,
        location=payload.location,
        station_status=payload.status,
        config=payload.config,
    )
    return StationResponse.model_validate(entity)


@router.get("/stations/{station_id}", response_model=StationResponse)
async def get_station(
    station_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return StationResponse.model_validate(
        await service.get_station(db, user_id=current_user.id, station_id=station_id)
    )


@router.patch("/stations/{station_id}", response_model=StationResponse)
async def update_station(
    station_id: str,
    payload: StationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.update_station(
        db, user_id=current_user.id, station_id=station_id, **payload.model_dump(exclude_unset=True)
    )
    return StationResponse.model_validate(entity)


@router.delete("/stations/{station_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_station(
    station_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    await service.delete_station(db, user_id=current_user.id, station_id=station_id)
