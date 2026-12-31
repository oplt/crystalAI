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
    MetricComparison,
    ModelComparisonResponse,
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


def _model_detail_response(entity) -> CrystalModelDetailResponse:
    detail = CrystalModelDetailResponse.model_validate(entity)
    detail.versions = [_version_response(version) for version in entity.versions]
    return detail


@router.get("/models", response_model=list[CrystalModelDetailResponse])
async def list_models(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[CrystalModelDetailResponse]:
    models = await service.list_models(db, user_id=current_user.id)
    return [_model_detail_response(model) for model in models]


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
    return _model_detail_response(model)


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


@router.delete("/model-versions/{version_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> None:
    await service.delete_model_version(db, user_id=current_user.id, version_id=version_id)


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


@router.get(
    "/model-versions/compare/{candidate_id}/to/{parent_id}",
    response_model=ModelComparisonResponse,
)
async def compare_model_versions(  # noqa: C901
    candidate_id: str,
    parent_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> ModelComparisonResponse:
    """Compare two model versions using their stored evaluation reports.

    Both versions must have recorded evaluations on the same dataset version.
    The comparison shows metric deltas and whether the candidate improved.
    """
    candidate = await service.get_model_version_evaluation_entity(
        db, user_id=current_user.id, version_id=candidate_id
    )
    parent = await service.get_model_version_evaluation_entity(
        db, user_id=current_user.id, version_id=parent_id
    )
    candidate_stored = evaluation_service.stored_evaluation(candidate)
    parent_stored = evaluation_service.stored_evaluation(parent)
    if candidate_stored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidate model version has no recorded evaluation.",
        )
    if parent_stored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Parent model version has no recorded evaluation.",
        )
    candidate_report, candidate_promotion = candidate_stored
    parent_report, parent_promotion = parent_stored
    # Verify both evaluations used the same dataset.
    if (
        candidate_report.link.dataset_version_id != parent_report.link.dataset_version_id
        or candidate_report.link.dataset_checksum != parent_report.link.dataset_checksum
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evaluations were not run on the same dataset version.",
        )
    comparisons: list[MetricComparison] = []

    def _compare(
        metric: str,
        cand: float | None,
        parent: float | None,
        higher_is_better: bool = True,
    ):
        if cand is None and parent is None:
            return
        delta = (cand - parent) if (cand is not None and parent is not None) else None
        improved = None
        if delta is not None:
            improved = delta > 0 if higher_is_better else delta < 0
        comparisons.append(
            MetricComparison(
                metric=metric,
                candidate_value=cand,
                parent_value=parent,
                delta=delta,
                improved=improved,
            )
        )

    # Detection metrics (higher is better)
    if candidate_report.detection and parent_report.detection:
        _compare("detection.ap50", candidate_report.detection.ap50, parent_report.detection.ap50)
        _compare(
            "detection.precision",
            candidate_report.detection.precision,
            parent_report.detection.precision,
        )
        _compare(
            "detection.recall",
            candidate_report.detection.recall,
            parent_report.detection.recall,
        )
    # Classification metrics (higher is better)
    if candidate_report.classification and parent_report.classification:
        _compare(
            "classification.accuracy",
            candidate_report.classification.accuracy,
            parent_report.classification.accuracy,
        )
        _compare(
            "classification.macro_f1",
            candidate_report.classification.macro_f1,
            parent_report.classification.macro_f1,
        )
    # Segmentation metrics (higher is better)
    if candidate_report.segmentation and parent_report.segmentation:
        _compare(
            "segmentation.mean_iou",
            candidate_report.segmentation.mean_iou,
            parent_report.segmentation.mean_iou,
        )
        _compare(
            "segmentation.mean_dice",
            candidate_report.segmentation.mean_dice,
            parent_report.segmentation.mean_dice,
        )
    # Anomaly metrics (higher is better)
    if candidate_report.anomaly and parent_report.anomaly:
        _compare(
            "anomaly.image_auroc",
            candidate_report.anomaly.image_auroc,
            parent_report.anomaly.image_auroc,
        )
        _compare(
            "anomaly.pixel_dice",
            candidate_report.anomaly.pixel_dice,
            parent_report.anomaly.pixel_dice,
        )
    # Operational rates (lower is better)
    _compare(
        "operational.false_accept_rate",
        candidate_report.operational.false_accept_rate,
        parent_report.operational.false_accept_rate,
        higher_is_better=False,
    )
    _compare(
        "operational.false_reject_rate",
        candidate_report.operational.false_reject_rate,
        parent_report.operational.false_reject_rate,
        higher_is_better=False,
    )
    return ModelComparisonResponse(
        candidate_version_id=candidate_id,
        parent_version_id=parent_id,
        dataset_version_id=candidate_report.link.dataset_version_id,
        candidate_report=candidate_report,
        parent_report=parent_report,
        comparisons=comparisons,
        candidate_promotion=candidate_promotion,
        parent_promotion=parent_promotion,
    )
