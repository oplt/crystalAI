"""HTTP routes for the crystal inspection domain."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal import service
from backend.modules.crystal.schemas import (
    CrystalModuleResponse,
    CrystalOverviewResponse,
    CrystalProjectResponse,
    CrystalStatusResponse,
)
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/status", response_model=CrystalStatusResponse)
async def get_crystal_status(
    _current_user: Principal = Depends(get_current_principal),
) -> CrystalStatusResponse:
    return CrystalStatusResponse(status="available")


@router.get("/overview", response_model=CrystalOverviewResponse)
async def get_crystal_overview(
    project_id: str | None = Query(default=None, min_length=1, max_length=128),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalOverviewResponse:
    overview = await service.get_overview(db, current_user.id, project_id=project_id)
    return CrystalOverviewResponse(
        project=(
            CrystalProjectResponse(id=overview.project.id, name=overview.project.name)
            if overview.project
            else None
        ),
        projects=[
            CrystalProjectResponse(id=project.id, name=project.name)
            for project in overview.projects
        ],
        accessible_project_count=overview.accessible_project_count,
        modules=[
            CrystalModuleResponse(key=module.key, available=module.available)
            for module in overview.modules
        ],
    )
