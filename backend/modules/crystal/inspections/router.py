"""HTTP routes for Crystal inspections."""

import json
import mimetypes
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.crystal.inspections.models import ExecutionStatus, InspectionDecision
from backend.modules.crystal.inspections.schemas import (
    MAX_RULES_JSON_BYTES,
    InspectionHistoryResponse,
    InspectionResultResponse,
    InspectionRuleSchema,
    InspectionStatusResponse,
    inspection_result_response,
    inspection_status_response,
    validate_rule_configuration,
)
from backend.modules.crystal.inspections.service import (
    InspectionService,
    cleanup_expired_evidence,
)
from backend.modules.crystal.uploads import read_bounded_upload
from backend.modules.identity.public import Principal

router = APIRouter()


def _evidence_media_type(inspection: Any) -> str:
    stored_type = (inspection.image_content_type or "").split(";", 1)[0].strip().lower()
    if stored_type and stored_type != "application/octet-stream":
        return stored_type
    return mimetypes.guess_type(inspection.image_storage_key)[0] or "application/octet-stream"


def _parse_rules(raw_rules: str) -> list[dict[str, Any]]:
    try:
        value = json.loads(raw_rules)
        if not isinstance(value, list):
            raise ValueError("Rules must be a JSON array.")
        for item in value:
            InspectionRuleSchema.model_validate(item)
        validate_rule_configuration(value)
        return value
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid rules JSON: {exc}",
        ) from exc


@router.post(
    "/inspections",
    response_model=InspectionStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_inspection(  # noqa: PLR0913, PLR0917
    model_version_id: str = Form(..., min_length=1, max_length=36),
    station_id: str | None = Form(default=None, min_length=1, max_length=36),
    recipe_version_id: str | None = Form(default=None, min_length=1, max_length=36),
    deployment_id: str | None = Form(default=None, min_length=1, max_length=36),
    product_id: str | None = Form(default=None, min_length=1, max_length=128),
    batch_id: str | None = Form(default=None, min_length=1, max_length=128),
    industrial_sequence_id: str | None = Form(default=None, min_length=1, max_length=128),
    rules: str = Form(default="[]", max_length=MAX_RULES_JSON_BYTES),
    idempotency_key: str | None = Form(default=None, max_length=128),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> InspectionStatusResponse:
    parsed_rules = _parse_rules(rules)
    inspection_service = InspectionService(db)
    entity = await inspection_service.create_inspection(
        user_id=current_user.id,
        model_version_id=model_version_id,
        filename=file.filename or "image.png",
        content=await read_bounded_upload(
            file, max_bytes=settings.STORAGE_MAX_OBJECT_BYTES, label="image"
        ),
        content_type=file.content_type or "application/octet-stream",
        rules=parsed_rules,
        idempotency_key=idempotency_key,
        station_id=station_id,
        recipe_version_id=recipe_version_id,
        deployment_id=deployment_id,
        product_id=product_id,
        batch_id=batch_id,
        industrial_sequence_id=industrial_sequence_id,
    )
    return inspection_status_response(entity)


@router.get("/inspections/history", response_model=InspectionHistoryResponse)
async def inspection_history(  # noqa: PLR0913, PLR0917
    execution_status: ExecutionStatus | None = Query(default=None, alias="status"),
    decision: InspectionDecision | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    cursor: str | None = Query(default=None, max_length=512),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> InspectionHistoryResponse:
    inspection_service = InspectionService(db)
    items, total, next_cursor = await inspection_service.list_history(
        user_id=current_user.id,
        status=execution_status,
        decision=decision,
        limit=limit,
        offset=offset,
        cursor=cursor,
    )
    return InspectionHistoryResponse(
        items=[inspection_status_response(item) for item in items],
        total=total,
        next_cursor=next_cursor,
    )


@router.get("/inspections", response_model=list[InspectionStatusResponse])
async def list_inspections(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[InspectionStatusResponse]:
    inspection_service = InspectionService(db)
    items, _, _ = await inspection_service.list_history(
        user_id=current_user.id,
        limit=100,
    )
    return [inspection_status_response(item) for item in items]


@router.post("/inspections/evidence/cleanup")
async def cleanup_inspection_evidence(
    retention_days: int = Query(default=settings.CRYSTAL_EVIDENCE_RETENTION_DAYS, ge=1, le=3650),
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> dict[str, int]:
    deleted = await cleanup_expired_evidence(
        db,
        user_id=current_user.id,
        retention_days=retention_days,
        limit=limit,
    )
    return {"deleted": deleted}


@router.get("/inspections/{inspection_id}/evidence", response_class=Response)
async def get_inspection_evidence(
    inspection_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> StreamingResponse:
    inspection_service = InspectionService(db)
    inspection, content_length, stream = await inspection_service.stream_evidence(
        user_id=current_user.id,
        inspection_id=inspection_id,
    )
    headers = {
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    }
    if content_length is not None:
        headers["Content-Length"] = str(content_length)
    return StreamingResponse(
        stream,
        media_type=_evidence_media_type(inspection),
        headers=headers,
    )


@router.get("/inspections/{inspection_id}/result", response_model=InspectionResultResponse)
async def get_inspection_result(
    inspection_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> InspectionResultResponse:
    inspection_service = InspectionService(db)
    inspection, result = await inspection_service.get_result(
        user_id=current_user.id,
        inspection_id=inspection_id,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inspection result is not available yet.",
        )
    return inspection_result_response(result, inspection_id=inspection.id)


@router.get(
    "/inspections/{inspection_id}",
    response_model=InspectionStatusResponse,
)
async def get_inspection(
    inspection_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> InspectionStatusResponse:
    inspection_service = InspectionService(db)
    entity = await inspection_service.get_inspection(
        user_id=current_user.id,
        inspection_id=inspection_id,
    )
    return inspection_status_response(entity)


@router.delete("/inspections/{inspection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_inspection(
    inspection_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    inspection_service = InspectionService(db)
    await inspection_service.delete_inspection(
        user_id=current_user.id,
        inspection_id=inspection_id,
    )
