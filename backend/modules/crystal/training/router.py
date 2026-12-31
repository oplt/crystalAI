import hashlib
import json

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
    EligibleCheckpointsResponse,
    ExternalTrainingImport,
    TrainingJobCreate,
    TrainingJobResponse,
    normalize_training_config,
)
from backend.modules.crystal.uploads import read_bounded_upload
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/training/jobs", response_model=list[TrainingJobResponse])
async def list_jobs(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        TrainingJobResponse.model_validate(x)
        for x in await service.list_jobs(db, user_id=current_user.id)
    ]


@router.get("/training/checkpoints/eligible", response_model=EligibleCheckpointsResponse)
async def list_eligible_checkpoints(
    dataset_version_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return await service.list_eligible_checkpoints(
        db, user_id=current_user.id, dataset_version_id=dataset_version_id
    )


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
        init_mode=str(payload.init_mode),
        source_model_version_id=payload.source_model_version_id,
        resume_job_id=payload.resume_job_id,
        freeze_layers=payload.freeze_layers,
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


@router.get("/training/jobs/{job_id}/remote-status")
async def get_remote_status(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    """Refresh the remote execution status from the provider (Kaggle/Colab)."""
    return await service.refresh_remote_status(db, user_id=current_user.id, job_id=job_id)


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
    content = await storage.download_bytes(key)
    if len(content) > min(
        settings.STORAGE_MAX_OBJECT_BYTES,
        settings.CRYSTAL_TRAINING_MAX_INPUT_BYTES,
    ):
        raise HTTPException(
            status_code=413,
            detail="External training package exceeds size limits.",
        )
    if hashlib.sha256(content).hexdigest() != entity.export_checksum:
        raise HTTPException(status_code=409, detail="External training package checksum mismatch.")
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="training-{job_id}.zip"'},
    )


@router.get("/training/jobs/{job_id}/notebook")
async def download_training_notebook(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.get_job(db, user_id=current_user.id, job_id=job_id)
    export = entity.portable_export_json or {}
    key = export.get("notebook_storage_key")
    checksum = export.get("notebook_checksum")
    if (
        entity.provider != "colab"
        or not isinstance(key, str)
        or key != f"crystal/training/{entity.id}/train-colab.ipynb"
    ):
        raise HTTPException(status_code=404, detail="Colab notebook not found.")
    if not checksum:
        raise HTTPException(
            status_code=409, detail="Notebook integrity evidence is missing; recreate this job."
        )
    content = await ObjectStorage().download_bytes(key)
    if len(content) > 64 * 1024 or hashlib.sha256(content).hexdigest() != checksum:
        raise HTTPException(status_code=409, detail="Colab notebook checksum or size is invalid.")
    return Response(
        content=content,
        media_type="application/x-ipynb+json",
        headers={"Content-Disposition": 'attachment; filename="training-colab.ipynb"'},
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
    metadata: str | None = Form(default=None, max_length=32 * 1024),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    try:
        evaluation_payload = json.loads(evaluation)
        if not isinstance(evaluation_payload, dict):
            raise ValueError("Evaluation must be a JSON object.")
        parsed = ExternalTrainingImport.model_validate(
            {
                "dataset_checksum": dataset_checksum,
                "evaluation": evaluation_payload,
                "model_name": model_name,
                "model_id": model_id,
                "version": version,
            }
        )
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"Invalid external import: {exc}") from exc

    try:
        metadata_payload = json.loads(metadata) if isinstance(metadata, str) else None
        if metadata_payload is not None and not isinstance(metadata_payload, dict):
            raise ValueError("Metadata must be a JSON object.")
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Invalid model metadata.") from exc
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
        metadata_json=metadata_payload,
        model_name=parsed.model_name,
        model_id=parsed.model_id,
        version=parsed.version,
    )
    return TrainingJobResponse.model_validate(entity)


@router.get("/training/jobs/{job_id}/remote-artifacts")
async def download_remote_artifacts(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    """Download training artifacts from a completed Kaggle kernel (bounded)."""
    return await service.download_remote_artifacts(db, user_id=current_user.id, job_id=job_id)


@router.post("/training/jobs/{job_id}/cancel", response_model=TrainingJobResponse)
async def cancel_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return TrainingJobResponse.model_validate(
        await service.cancel_job(db, user_id=current_user.id, job_id=job_id)
    )


@router.delete("/training/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> None:
    await service.delete_job(db, user_id=current_user.id, job_id=job_id)
