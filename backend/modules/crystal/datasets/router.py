import json
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.crystal.datasets import export_service, import_service, service
from backend.modules.crystal.datasets.schemas import (
    DatasetClassCreate,
    DatasetClassResponse,
    DatasetCreate,
    DatasetItemResponse,
    DatasetResponse,
    DatasetVersionCreate,
    DatasetVersionResponse,
)
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.crystal.uploads import read_bounded_upload
from backend.modules.identity.public import Principal

router = APIRouter()
MAX_ANNOTATIONS = 1000


@router.get("/datasets", response_model=list[DatasetResponse])
async def list_datasets(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        DatasetResponse.model_validate(x)
        for x in await service.list_datasets(db, user_id=current_user.id)
    ]


@router.post("/datasets", response_model=DatasetResponse, status_code=status.HTTP_201_CREATED)
async def create_dataset(
    payload: DatasetCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.create_dataset(
        db,
        user_id=current_user.id,
        name=payload.name,
        description=payload.description,
        license=payload.license,
    )
    return DatasetResponse.model_validate(entity)


@router.get("/datasets/{dataset_id}", response_model=DatasetResponse)
async def get_dataset(
    dataset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return DatasetResponse.model_validate(
        await service.get_dataset(db, user_id=current_user.id, dataset_id=dataset_id)
    )


@router.delete("/datasets/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dataset(
    dataset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> None:
    await service.delete_dataset(db, user_id=current_user.id, dataset_id=dataset_id)


@router.get("/datasets/{dataset_id}/classes", response_model=list[DatasetClassResponse])
async def list_classes(
    dataset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        DatasetClassResponse.model_validate(x)
        for x in await service.list_classes(db, user_id=current_user.id, dataset_id=dataset_id)
    ]


@router.post(
    "/datasets/{dataset_id}/classes",
    response_model=DatasetClassResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_class(
    dataset_id: str,
    payload: DatasetClassCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.add_class(
        db,
        user_id=current_user.id,
        dataset_id=dataset_id,
        class_id=payload.class_id,
        name=payload.name,
        color=payload.color,
    )
    return DatasetClassResponse.model_validate(entity)


@router.get("/datasets/{dataset_id}/items", response_model=list[DatasetItemResponse])
async def list_items(
    dataset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        DatasetItemResponse.model_validate(x)
        for x in await service.list_items(db, user_id=current_user.id, dataset_id=dataset_id)
    ]


@router.post(
    "/datasets/{dataset_id}/items",
    response_model=DatasetItemResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_item(  # noqa: PLR0913, PLR0917
    dataset_id: str,
    file: UploadFile = File(...),
    annotations: str = Form(default="[]", max_length=64 * 1024),
    sequence_key: str | None = Form(default=None, min_length=1, max_length=128),
    inspection_id: str | None = Form(default=None, min_length=1, max_length=36),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    try:
        parsed = json.loads(annotations)
        if not isinstance(parsed, list):
            raise ValueError("Annotations must be a JSON array.")
        if len(parsed) > MAX_ANNOTATIONS:
            raise ValueError("Annotations exceed the supported limit.")
        normalized = []
        for item in parsed:
            if not isinstance(item, dict):
                raise ValueError("Each annotation must be a JSON object.")
            for key in ("class_id", "x", "y", "width", "height"):
                if key not in item:
                    raise ValueError(f"Annotation is missing '{key}'.")
            normalized.append(
                {
                    "class_id": int(item["class_id"]),
                    "x": float(item["x"]),
                    "y": float(item["y"]),
                    "width": float(item["width"]),
                    "height": float(item["height"]),
                }
            )
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid YOLO annotation: {exc}") from exc
    content = await read_bounded_upload(
        file, max_bytes=settings.STORAGE_MAX_OBJECT_BYTES, label="dataset image"
    )
    entity = await service.add_item(
        db,
        user_id=current_user.id,
        dataset_id=dataset_id,
        filename=file.filename or "image.png",
        content=content,
        content_type=file.content_type or "application/octet-stream",
        annotations=normalized,
        sequence_key=sequence_key,
        inspection_id=inspection_id,
    )
    return DatasetItemResponse.model_validate(entity)


@router.get("/datasets/{dataset_id}/versions", response_model=list[DatasetVersionResponse])
async def list_versions(
    dataset_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return [
        DatasetVersionResponse.model_validate(x)
        for x in await service.list_versions(db, user_id=current_user.id, dataset_id=dataset_id)
    ]


@router.post(
    "/datasets/{dataset_id}/versions",
    response_model=DatasetVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_version(
    dataset_id: str,
    payload: DatasetVersionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.create_version(
        db,
        user_id=current_user.id,
        dataset_id=dataset_id,
        version=payload.version,
        train_ratio=payload.train_ratio,
        validation_ratio=payload.validation_ratio,
        test_ratio=payload.test_ratio,
        seed=payload.seed,
        split_policy=payload.split_policy,
    )
    return DatasetVersionResponse.model_validate(entity)


@router.post("/dataset-versions/{version_id}/publish", response_model=DatasetVersionResponse)
async def publish_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return DatasetVersionResponse.model_validate(
        await service.publish_version(db, user_id=current_user.id, version_id=version_id)
    )


@router.post(
    "/datasets/{dataset_id}/import",
    response_model=DatasetVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_native_dataset(  # noqa: PLR0913, PLR0917
    dataset_id: str,
    source_format: Literal[
        "mvtec", "visa", "mot", "coco", "yolo", "classification", "segmentation"
    ] = Form(...),
    version: str = Form(..., min_length=1, max_length=64),
    license_metadata: str = Form(default="{}", max_length=16384),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    try:
        license_info = json.loads(license_metadata)
        if not isinstance(license_info, dict):
            raise ValueError("License metadata must be an object.")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid license metadata.") from exc
    content = await read_bounded_upload(
        file, max_bytes=settings.STORAGE_MAX_OBJECT_BYTES, label="native dataset archive"
    )
    entity = await import_service.import_version(
        db,
        user_id=current_user.id,
        dataset_id=dataset_id,
        version=version,
        source_format=source_format,
        content=content,
        license_metadata=license_info,
    )
    return DatasetVersionResponse.model_validate(entity)


@router.get("/dataset-versions/{version_id}/export")
async def export_native_version(
    version_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    content = await export_service.export_version(
        db, user_id=current_user.id, version_id=version_id
    )
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="dataset-snapshot.zip"'},
    )
