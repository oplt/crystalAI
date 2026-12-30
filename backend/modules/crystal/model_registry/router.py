"""HTTP routes for Crystal model registry."""

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.crystal.evaluation import service as evaluation_service
from backend.modules.crystal.evaluation.schemas import (
    EvaluationJobRequest,
    EvaluationOutcomeResponse,
    StoredEvaluationResponse,
)
from backend.modules.crystal.model_registry import service
from backend.modules.crystal.model_registry.schemas import (
    CrystalModelCreate,
    CrystalModelDetailResponse,
    CrystalModelResponse,
    CrystalModelVersionResponse,
)
from backend.modules.crystal.model_registry.validation import MAX_ARTIFACT_BYTES
from backend.modules.crystal.uploads import read_bounded_upload
from backend.modules.identity.public import Principal

router = APIRouter()


def _version_response(entity) -> CrystalModelVersionResponse:
    response = CrystalModelVersionResponse.model_validate(entity)
    for field, value in evaluation_service.evaluation_summary(entity).items():
        setattr(response, field, value)
    return response


@router.get("/models", response_model=list[CrystalModelResponse])
async def list_models(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[CrystalModelResponse]:
    models = await service.list_models(db, user_id=current_user.id)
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
    detail = CrystalModelDetailResponse.model_validate(model)
    detail.versions = [_version_response(version) for version in model.versions]
    return detail


@router.delete("/models/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model(
    model_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> None:
    await service.delete_model(db, user_id=current_user.id, model_id=model_id)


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
        filename=file.filename or ("model.pt" if model_format.lower() == "pt" else "model.onnx"),
        content=content,
        metadata_json=metadata_json,
    )
    await service.queue_model_conversion(db, entity)
    return _version_response(entity)


@router.get("/models/{model_id}/versions", response_model=list[CrystalModelVersionResponse])
async def list_model_versions(
    model_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[CrystalModelVersionResponse]:
    versions = await service.list_model_versions(db, user_id=current_user.id, model_id=model_id)
    return [_version_response(v) for v in versions]


@router.post("/model-versions/{version_id}/validate", response_model=CrystalModelVersionResponse)
async def validate_model_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelVersionResponse:
    entity = await service.validate_model_version(
        db, user_id=current_user.id, version_id=version_id
    )
    return _version_response(entity)


@router.post("/model-versions/{version_id}/approve", response_model=CrystalModelVersionResponse)
async def approve_model_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelVersionResponse:
    entity = await service.approve_model_version(db, user_id=current_user.id, version_id=version_id)
    return _version_response(entity)


@router.post("/model-versions/{version_id}/archive", response_model=CrystalModelVersionResponse)
async def archive_model_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CrystalModelVersionResponse:
    entity = await service.archive_model_version(db, user_id=current_user.id, version_id=version_id)
    return _version_response(entity)


@router.post(
    "/model-versions/{version_id}/evaluation",
    response_model=EvaluationOutcomeResponse,
)
async def record_model_version_evaluation_endpoint(
    version_id: str,
    payload: EvaluationJobRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> EvaluationOutcomeResponse:
    """Execute a bounded evaluation job and persist its evidence on the version."""
    if payload.link.model_version_id != version_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Evaluation link must reference the addressed model version.",
        )
    report = evaluation_service.run_evaluation(
        link=payload.link,
        inputs=payload.inputs,
        evidence_kind=payload.evidence_kind,
    )
    promotion = (
        evaluation_service.evaluate_promotion_policy(report, payload.policy)
        if payload.policy
        else None
    )
    await evaluation_service.record_model_version_evaluation(
        db,
        model_version_id=version_id,
        report=report,
        promotion=promotion,
        user_id=current_user.id,
    )
    return EvaluationOutcomeResponse(report=report, promotion=promotion)


@router.get(
    "/model-versions/{version_id}/evaluation",
    response_model=StoredEvaluationResponse,
)
async def get_model_version_evaluation(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> StoredEvaluationResponse:
    entity = await service.get_model_version_evaluation_entity(
        db, user_id=current_user.id, version_id=version_id
    )
    stored = evaluation_service.stored_evaluation(entity)
    if stored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No evaluation evidence is recorded for this model version.",
        )
    report, promotion = stored
    provenance = entity.provenance_json or {}
    recorded_at = provenance.get("evaluation", {}).get("recorded_at")
    return StoredEvaluationResponse(
        report=report,
        promotion=promotion,
        recorded_at=recorded_at or entity.updated_at,
    )
