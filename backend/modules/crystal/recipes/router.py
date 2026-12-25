from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.crystal.inspections.schemas import (
    InspectionStatusResponse,
    inspection_status_response,
)
from backend.modules.crystal.inspections.service import InspectionService
from backend.modules.crystal.recipes import service
from backend.modules.crystal.recipes.schemas import (
    DeploymentCreate,
    DeploymentResponse,
    RecipeCreate,
    RecipeResponse,
    RecipeUpdate,
    RecipeVersionCreate,
    RecipeVersionResponse,
)
from backend.modules.crystal.uploads import read_bounded_upload
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/recipes", response_model=list[RecipeResponse])
async def list_recipes(
    project_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        RecipeResponse.model_validate(x)
        for x in await service.list_recipes(db, user_id=current_user.id, project_id=project_id)
    ]


@router.post("/recipes", response_model=RecipeResponse, status_code=status.HTTP_201_CREATED)
async def create_recipe(
    payload: RecipeCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return RecipeResponse.model_validate(
        await service.create_recipe(
            db,
            user_id=current_user.id,
            project_id=payload.project_id,
            name=payload.name,
            description=payload.description,
        )
    )


@router.get("/recipes/{recipe_id}", response_model=RecipeResponse)
async def get_recipe(
    recipe_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.get_recipe(db, user_id=current_user.id, recipe_id=recipe_id)
    return RecipeResponse.model_validate(entity)


@router.patch("/recipes/{recipe_id}", response_model=RecipeResponse)
async def update_recipe(
    recipe_id: str,
    payload: RecipeUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.update_recipe(
        db, user_id=current_user.id, recipe_id=recipe_id, **payload.model_dump(exclude_unset=True)
    )
    return RecipeResponse.model_validate(entity)


@router.get("/recipes/{recipe_id}/versions", response_model=list[RecipeVersionResponse])
async def list_versions(
    recipe_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        RecipeVersionResponse.model_validate(x)
        for x in await service.list_versions(db, user_id=current_user.id, recipe_id=recipe_id)
    ]


@router.post(
    "/recipes/{recipe_id}/versions",
    response_model=RecipeVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_version(
    recipe_id: str,
    payload: RecipeVersionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.create_version(
        db,
        user_id=current_user.id,
        recipe_id=recipe_id,
        version=payload.version,
        model_version_id=payload.model_version_id,
        preprocessing=payload.preprocessing,
        regions=payload.regions_of_interest,
        rules=payload.rules,
        timeout_settings=payload.timeout_settings,
        evidence_retention=payload.evidence_retention,
        stages=payload.stages,
    )
    return RecipeVersionResponse.model_validate(entity)


@router.post("/recipe-versions/{version_id}/publish", response_model=RecipeVersionResponse)
async def publish_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return RecipeVersionResponse.model_validate(
        await service.publish_version(db, user_id=current_user.id, version_id=version_id)
    )


@router.get("/recipe-versions/{version_id}", response_model=RecipeVersionResponse)
async def get_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return RecipeVersionResponse.model_validate(
        await service.get_version_entity(db, user_id=current_user.id, version_id=version_id)
    )


@router.post("/recipe-versions/{version_id}/test", response_model=InspectionStatusResponse)
async def test_version(
    version_id: str,
    project_id: str = Form(..., min_length=1, max_length=128),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    version = await service.get_version_entity(db, user_id=current_user.id, version_id=version_id)
    recipe = await service.get_recipe(db, user_id=current_user.id, recipe_id=version.recipe_id)
    if recipe.project_id != project_id:
        raise HTTPException(status_code=404, detail="Recipe version not found in project.")
    content = await read_bounded_upload(
        file, max_bytes=settings.STORAGE_MAX_OBJECT_BYTES, label="recipe test image"
    )
    entity = await InspectionService(db).create_inspection(
        user_id=current_user.id,
        project_id=project_id,
        model_version_id=version.model_version_id,
        filename=file.filename or "recipe-test.png",
        content=content,
        content_type=file.content_type or "application/octet-stream",
        rules=version.rules_json,
        recipe_version_id=version.id,
    )
    return inspection_status_response(entity)


@router.get("/deployments", response_model=list[DeploymentResponse])
async def list_deployments(
    project_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        DeploymentResponse.model_validate(x)
        for x in await service.list_deployments(db, user_id=current_user.id, project_id=project_id)
    ]


@router.post("/deployments", response_model=DeploymentResponse, status_code=status.HTTP_201_CREATED)
async def activate_deployment(
    payload: DeploymentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.activate_deployment(
        db,
        user_id=current_user.id,
        project_id=payload.project_id,
        station_id=payload.station_id,
        recipe_version_id=payload.recipe_version_id,
    )
    return DeploymentResponse.model_validate(entity)


@router.post("/deployments/{deployment_id}/rollback", response_model=DeploymentResponse)
async def rollback_deployment(
    deployment_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return DeploymentResponse.model_validate(
        await service.rollback_deployment(db, user_id=current_user.id, deployment_id=deployment_id)
    )
