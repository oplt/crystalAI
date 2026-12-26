import asyncio
import hashlib
import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.core.storage import ObjectStorage
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.crystal.model_registry.validation import MAX_ARTIFACT_BYTES
from backend.modules.crystal.training import service
from backend.modules.crystal.training.schemas import (
    ExternalTrainingImport,
    HeldOutEvaluation,
    TrainingJobCreate,
    TrainingJobResponse,
    normalize_training_config,
)
from backend.modules.crystal.uploads import read_bounded_upload
from backend.modules.identity.public import Principal

router = APIRouter()


def _read_local_package(key: str) -> bytes:
    root = Path(settings.STORAGE_LOCAL_ROOT).resolve()
    target = (root / key).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status_code=404, detail="External training package not found.")
    return target.read_bytes()


@router.get("/training/jobs", response_model=list[TrainingJobResponse])
async def list_jobs(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        TrainingJobResponse.model_validate(x)
        for x in await service.list_jobs(db, user_id=current_user.id)
    ]


@router.post(
    "/training/jobs", response_model=TrainingJobResponse, status_code=status.HTTP_202_ACCEPTED
)
async def create_job(
    payload: TrainingJobCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    try:
        config = normalize_training_config(
            payload.config,
            epochs=payload.epochs,
            batch_size=payload.batch_size,
            image_size=payload.image_size,
            learning_rate=payload.learning_rate,
            seed=payload.seed,
            base_model=payload.base_model,
            device=payload.device,
            quality_gates=payload.quality_gates,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    entity = await service.create_job(
        db,
        user_id=current_user.id,
        dataset_version_id=payload.dataset_version_id,
        model_id=payload.model_id,
        name=payload.name,
        provider=payload.provider,
        config=config,
        idempotency_key=payload.idempotency_key,
        seed=payload.seed,
        timeout_seconds=payload.timeout_seconds,
        max_items=payload.max_items,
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
    result = {
        "job_id": entity.id,
        "dataset_version_id": entity.dataset_version_id,
        "portable_export": entity.portable_export_json,
        "metrics": entity.metrics_json,
        "export_storage_key": entity.export_storage_key,
        "export_checksum": entity.export_checksum,
        "download_url": None,
    }
    if entity.export_storage_key:
        storage = ObjectStorage()
        if storage.is_configured:
            try:
                result["download_url"] = await storage.presigned_download_url(
                    entity.export_storage_key,
                    expires_in=300,
                )
            except Exception as exc:
                raise HTTPException(
                    status_code=503,
                    detail="Training package download is unavailable.",
                ) from exc
        else:
            result["download_url"] = f"/api/v1/crystal/training/jobs/{job_id}/package"
    return result


@router.get("/training/jobs/{job_id}/package")
async def download_training_package(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.get_job(db, user_id=current_user.id, job_id=job_id)
    key = entity.export_storage_key
    if not key or not entity.export_checksum or not key.endswith("/external-import.zip"):
        raise HTTPException(status_code=404, detail="External training package not found.")
    storage = ObjectStorage()
    if storage.is_configured:
        content = await storage.download_bytes(key)
    else:
        content = await asyncio.to_thread(_read_local_package, key)
    if hashlib.sha256(content).hexdigest() != entity.export_checksum:
        raise HTTPException(status_code=409, detail="External training package checksum mismatch.")
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="training-{job_id}.zip"'},
    )


@router.post(
    "/training/jobs/{job_id}/import",
    response_model=TrainingJobResponse,
)
@router.post(
    "/training/jobs/{job_id}/import-complete",
    response_model=TrainingJobResponse,
)
async def import_external_training(  # noqa: PLR0913, PLR0917
    job_id: str,
    dataset_checksum: str = Form(...),
    evaluation: str = Form(..., max_length=16 * 1024),
    model_name: str | None = Form(default=None, min_length=1, max_length=128),
    model_id: str | None = Form(default=None, min_length=1, max_length=36),
    version: str | None = Form(default=None, min_length=1, max_length=64),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    try:
        evaluation_payload = json.loads(evaluation)
        if not isinstance(evaluation_payload, dict):
            raise ValueError("Evaluation must be a JSON object.")
        parsed = ExternalTrainingImport(
            dataset_checksum=dataset_checksum,
            evaluation=HeldOutEvaluation.model_validate(evaluation_payload),
            model_name=model_name,
            model_id=model_id,
            version=version,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"Invalid external import: {exc}") from exc

    content = await read_bounded_upload(
        file,
        max_bytes=min(settings.STORAGE_MAX_OBJECT_BYTES, MAX_ARTIFACT_BYTES),
        label="external training artifact",
    )
    entity = await service.complete_external_import(
        db,
        user_id=current_user.id,
        job_id=job_id,
        filename=file.filename or "external-model.onnx",
        content=content,
        dataset_checksum=parsed.dataset_checksum,
        evaluation=parsed.evaluation.model_dump(mode="json"),
        model_name=parsed.model_name,
        model_id=parsed.model_id,
        version=parsed.version,
    )
    return TrainingJobResponse.model_validate(entity)


@router.post("/training/jobs/{job_id}/cancel", response_model=TrainingJobResponse)
async def cancel_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return TrainingJobResponse.model_validate(
        await service.cancel_job(db, user_id=current_user.id, job_id=job_id)
    )
