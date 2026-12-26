"""Validate linked operational records before writes or storage side effects."""

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.inspections.models import CrystalInspection
from backend.modules.crystal.recipes.models import CrystalDeployment, CrystalRecipeVersion
from backend.modules.crystal.repository import workspace_get
from backend.modules.crystal.stations.models import CrystalStation


async def require_station(db: AsyncSession, station_id: str | None) -> None:
    if station_id is not None and await workspace_get(db, CrystalStation, station_id) is None:
        raise HTTPException(status_code=404, detail="Station not found.")


async def require_inspection(db: AsyncSession, inspection_id: str | None) -> None:
    if (
        inspection_id is not None
        and await workspace_get(db, CrystalInspection, inspection_id) is None
    ):
        raise HTTPException(status_code=404, detail="Inspection not found.")


async def validate_inspection_links(
    db: AsyncSession,
    *,
    model_version_id: str,
    station_id: str | None,
    recipe_version_id: str | None,
    deployment_id: str | None,
) -> None:
    await require_station(db, station_id)
    if deployment_id is not None:
        deployment = await workspace_get(db, CrystalDeployment, deployment_id)
        if deployment is None:
            raise HTTPException(status_code=404, detail="Deployment not found.")
        if deployment.station_id != station_id or deployment.recipe_version_id != recipe_version_id:
            raise HTTPException(status_code=409, detail="Inspection deployment links do not match.")
    if recipe_version_id is not None:
        recipe = await workspace_get(db, CrystalRecipeVersion, recipe_version_id)
        if recipe is None:
            raise HTTPException(status_code=404, detail="Recipe version not found.")
        if recipe.model_version_id != model_version_id:
            raise HTTPException(status_code=409, detail="Inspection recipe model does not match.")
