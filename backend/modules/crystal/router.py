"""HTTP routes for the crystal inspection domain."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal import service
from backend.modules.crystal.cameras.router import router as cameras_router
from backend.modules.crystal.datasets.router import router as datasets_router
from backend.modules.crystal.hardening import production_readiness
from backend.modules.crystal.inspections.router import router as inspections_router
from backend.modules.crystal.integrations.router import router as industrial_integrations_router
from backend.modules.crystal.model_registry.router import router as model_registry_router
from backend.modules.crystal.recipes.router import router as recipes_router
from backend.modules.crystal.schemas import (
    CrystalModuleResponse,
    CrystalOverviewResponse,
    CrystalProjectResponse,
    CrystalStatusResponse,
)
from backend.modules.crystal.stations.router import router as stations_router
from backend.modules.crystal.training.router import router as training_router
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()
router.include_router(cameras_router)
router.include_router(model_registry_router)
router.include_router(inspections_router)
router.include_router(stations_router)
router.include_router(recipes_router)
router.include_router(datasets_router)
router.include_router(training_router)
router.include_router(industrial_integrations_router)


@router.get("/production-readiness")
async def get_crystal_production_readiness(
    _current_user: Principal = Depends(get_current_principal),
):
    return production_readiness()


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
