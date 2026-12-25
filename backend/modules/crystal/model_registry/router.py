"""HTTP routes for Crystal model registry."""

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.crystal.model_registry import service
from backend.modules.crystal.model_registry.schemas import (
    CrystalModelCreate,
    CrystalModelDetailResponse,
    CrystalModelResponse,
    CrystalModelVersionResponse,
)
from backend.modules.crystal.model_registry.validation import MAX_ARTIFACT_BYTES
from backend.modules.crystal.uploads import read_bounded_upload
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/models", response_model=list[CrystalModelResponse])
async def list_models(
    project_id: str | None = Query(default=None, min_length=1, max_length=128),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[CrystalModelResponse]:
    models = await service.list_models(db, user_id=current_user.id, project_id=project_id)
    return [CrystalModelResponse.model_validate(m) for m in models]


@router.post("/models", response_model=CrystalModelResponse, status_code=status.HTTP_201_CREATED)
async def create_model(
    payload: CrystalModelCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelResponse:
    model = await service.create_model(
        db,
        user_id=current_user.id,
        project_id=payload.project_id,
        name=payload.name,
        task_type=payload.task_type,
        description=payload.description,
        license=payload.license,
    )
    return CrystalModelResponse.model_validate(model)


@router.get("/models/{model_id}", response_model=CrystalModelDetailResponse)
async def get_model(
    model_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelDetailResponse:
    model = await service.get_model(db, user_id=current_user.id, model_id=model_id)
    return CrystalModelDetailResponse.model_validate(model)


@router.post(
    "/models/{model_id}/versions",
    response_model=CrystalModelVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_model_version(  # noqa: PLR0913, PLR0917 - multipart form boundary
    model_id: str,
    version: str = Form(..., min_length=1, max_length=64),
    model_format: str = Form(default="onnx", alias="format"),
    metadata: str = Form(default="{}", max_length=16 * 1024),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelVersionResponse:
    try:
        metadata_json = json.loads(metadata)
        if not isinstance(metadata_json, dict):
            raise ValueError("Metadata must be a JSON object.")
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid metadata JSON: {exc}"
        ) from exc

    content = await read_bounded_upload(
        file,
        max_bytes=min(settings.STORAGE_MAX_OBJECT_BYTES, MAX_ARTIFACT_BYTES),
        label="model artifact",
    )
    entity = await service.upload_model_version(
        db,
        user_id=current_user.id,
        model_id=model_id,
        version=version,
        model_format=model_format,
        filename=file.filename or "model.onnx",
        content=content,
        metadata_json=metadata_json,
    )
    return CrystalModelVersionResponse.model_validate(entity)


@router.get("/models/{model_id}/versions", response_model=list[CrystalModelVersionResponse])
async def list_model_versions(
    model_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[CrystalModelVersionResponse]:
    versions = await service.list_model_versions(db, user_id=current_user.id, model_id=model_id)
    return [CrystalModelVersionResponse.model_validate(v) for v in versions]


@router.post("/model-versions/{version_id}/validate", response_model=CrystalModelVersionResponse)
async def validate_model_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelVersionResponse:
    entity = await service.validate_model_version(
        db, user_id=current_user.id, version_id=version_id
    )
    return CrystalModelVersionResponse.model_validate(entity)


@router.post("/model-versions/{version_id}/approve", response_model=CrystalModelVersionResponse)
async def approve_model_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelVersionResponse:
    entity = await service.approve_model_version(db, user_id=current_user.id, version_id=version_id)
    return CrystalModelVersionResponse.model_validate(entity)


@router.post("/model-versions/{version_id}/archive", response_model=CrystalModelVersionResponse)
async def archive_model_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelVersionResponse:
    entity = await service.archive_model_version(db, user_id=current_user.id, version_id=version_id)
    return CrystalModelVersionResponse.model_validate(entity)
