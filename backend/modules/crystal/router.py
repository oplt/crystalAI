"""HTTP routes for the crystal inspection domain."""

from dataclasses import asdict

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal import service
from backend.modules.crystal.analytics.router import router as analytics_router
from backend.modules.crystal.calibration.router import router as calibration_router
from backend.modules.crystal.cameras.router import router as cameras_router
from backend.modules.crystal.datasets.router import router as datasets_router
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.crystal.hardening import production_readiness
from backend.modules.crystal.inspections.router import router as inspections_router
from backend.modules.crystal.integrations.router import router as industrial_integrations_router
from backend.modules.crystal.model_registry.router import router as model_registry_router
from backend.modules.crystal.recipes.router import router as recipes_router
from backend.modules.crystal.robotics.router import router as robotics_router
from backend.modules.crystal.schemas import (
    CrystalModuleResponse,
    CrystalOverviewResponse,
    CrystalStatusResponse,
    TrainingProviderCapabilityResponse,
)
from backend.modules.crystal.stations.router import router as stations_router
from backend.modules.crystal.training.router import router as training_router
from backend.modules.identity.public import Principal

router = APIRouter()
router.include_router(analytics_router)
router.include_router(cameras_router)
router.include_router(calibration_router)
router.include_router(model_registry_router)
router.include_router(inspections_router)
router.include_router(stations_router)
router.include_router(recipes_router)
router.include_router(datasets_router)
router.include_router(training_router)
router.include_router(industrial_integrations_router)
router.include_router(robotics_router)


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
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalOverviewResponse:
    overview = await service.get_overview(db, current_user.id)
    return CrystalOverviewResponse(
        role=overview.role,
        modules=[
            CrystalModuleResponse(
                providers={
                    key: TrainingProviderCapabilityResponse(**asdict(value))
                    for key, value in module.providers.items()
                }
                if module.providers is not None
                else None,
                key=module.key,
                available=module.available,
                state=module.state,
                eligible_for_production=module.eligible_for_production,
                reason=module.reason,
            )
            for module in overview.modules
        ],
    )
