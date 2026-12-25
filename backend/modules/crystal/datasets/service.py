import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.datasets.models import (
    CrystalDataset,
    CrystalDatasetClass,
    CrystalDatasetItem,
    CrystalDatasetVersion,
    DatasetVersionStatus,
)
from backend.modules.crystal.permissions import authorize_project

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


async def _put(storage_key: str, content: bytes, content_type: str) -> None:
    storage = ObjectStorage()
    if storage.is_configured:
        await storage.upload_bytes(object_key=storage_key, body=content, content_type=content_type)
        return
    if (
        storage_key.startswith("/")
        or "\\" in storage_key
        or "\x00" in storage_key
        or any(part in {"", ".", ".."} for part in storage_key.split("/"))
    ):
        raise ValueError("Invalid dataset storage key.")
    target = Path(settings.STORAGE_LOCAL_ROOT) / storage_key
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


async def list_datasets(
    db: AsyncSession, *, user_id: str, project_id: str | None
) -> list[CrystalDataset]:
    if project_id:
        await authorize_project(db, user_id, project_id)
    stmt = select(CrystalDataset).order_by(CrystalDataset.created_at.desc())
    if project_id:
        stmt = stmt.where(CrystalDataset.project_id == project_id)
    return list((await db.execute(stmt)).scalars().all())


async def create_dataset(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    name: str,
    description: str | None,
    license: dict | None = None,
) -> CrystalDataset:
    await authorize_project(db, user_id, project_id, editor=True)
    entity = CrystalDataset(
        project_id=project_id,
        name=name,
        description=description,
        license_json=license or {},
        created_by_id=user_id,
    )
    db.add(entity)
    try:
        await db.flush()
        await AuditRepository(db).log(
            "crystal.dataset.created",
            user_id=user_id,
            resource_type="crystal_dataset",
            resource_id=entity.id,
        )
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail=f"Dataset '{name}' already exists in project."
        ) from exc


async def get_dataset(db: AsyncSession, *, user_id: str, dataset_id: str) -> CrystalDataset:
    entity = await db.get(CrystalDataset, dataset_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    await authorize_project(db, user_id, entity.project_id)
    return entity


async def list_classes(
    db: AsyncSession, *, user_id: str, dataset_id: str
) -> list[CrystalDatasetClass]:
    await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    result = await db.execute(
        select(CrystalDatasetClass)
        .where(CrystalDatasetClass.dataset_id == dataset_id)
        .order_by(CrystalDatasetClass.class_id)
    )
    return list(result.scalars().all())


async def add_class(
    db: AsyncSession, *, user_id: str, dataset_id: str, class_id: int, name: str, color: str | None
) -> CrystalDatasetClass:
    dataset = await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    await authorize_project(db, user_id, dataset.project_id, editor=True)
    entity = CrystalDatasetClass(dataset_id=dataset_id, class_id=class_id, name=name, color=color)
    db.add(entity)
    try:
        await db.flush()
        await AuditRepository(db).log(
            "crystal.dataset_class.created",
            user_id=user_id,
            resource_type="crystal_dataset_class",
            resource_id=entity.id,
        )
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail="A dataset class with that ID or name already exists."
        ) from exc


async def list_items(
    db: AsyncSession, *, user_id: str, dataset_id: str
) -> list[CrystalDatasetItem]:
    await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    result = await db.execute(
        select(CrystalDatasetItem)
        .where(CrystalDatasetItem.dataset_id == dataset_id)
        .order_by(CrystalDatasetItem.created_at.desc())
    )
    return list(result.scalars().all())


async def add_item(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    dataset_id: str,
    filename: str,
    content: bytes,
    content_type: str,
    annotations: list[dict],
    sequence_key: str | None,
    inspection_id: str | None,
) -> CrystalDatasetItem:
    dataset = await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    await authorize_project(db, user_id, dataset.project_id, editor=True)
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXTENSIONS or not content:
        raise HTTPException(
            status_code=400, detail="Dataset items require a supported, non-empty image."
        )
    class_ids = {
        row.class_id for row in await list_classes(db, user_id=user_id, dataset_id=dataset_id)
    }
    for annotation in annotations:
        if annotation["class_id"] not in class_ids:
            raise HTTPException(
                status_code=400, detail=f"Unknown dataset class ID: {annotation['class_id']}"
            )
    checksum = hashlib.sha256(content).hexdigest()
    storage_key = f"crystal/datasets/{dataset.project_id}/{dataset_id}/{uuid4()}{suffix}"
    await _put(storage_key, content, content_type)
    entity = CrystalDatasetItem(
        dataset_id=dataset_id,
        inspection_id=inspection_id,
        filename=filename,
        storage_key=storage_key,
        checksum=checksum,
        content_type=content_type,
        size_bytes=len(content),
        sequence_key=sequence_key.strip() if sequence_key else None,
        annotations_json=annotations,
        created_by_id=user_id,
    )
    db.add(entity)
    try:
        await db.flush()
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail="This image checksum already exists in the dataset."
        ) from None


async def list_versions(
    db: AsyncSession, *, user_id: str, dataset_id: str
) -> list[CrystalDatasetVersion]:
    await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    result = await db.execute(
        select(CrystalDatasetVersion)
        .where(CrystalDatasetVersion.dataset_id == dataset_id)
        .order_by(CrystalDatasetVersion.created_at.desc())
    )
    return list(result.scalars().all())


RATIO_TOLERANCE = 0.0001


def _split_for_key(
    key: str,
    seed: int,
    train_ratio: float,
    validation_ratio: float,
) -> str:
    digest = hashlib.sha256(f"{seed}:{key}".encode()).digest()
    value = int.from_bytes(digest[:4], "big") / 2**32
    if value < train_ratio:
        return "train"
    if value < train_ratio + validation_ratio:
        return "validation"
    return "test"


async def create_version(  # noqa: PLR0913, C901
    db: AsyncSession,
    *,
    user_id: str,
    dataset_id: str,
    version: str,
    train_ratio: float,
    validation_ratio: float,
    test_ratio: float,
    seed: int,
) -> CrystalDatasetVersion:
    dataset = await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    await authorize_project(db, user_id, dataset.project_id, editor=True)
    if abs(train_ratio + validation_ratio + test_ratio - 1.0) > RATIO_TOLERANCE:
        raise HTTPException(
            status_code=400, detail="Train, validation and test ratios must sum to 1."
        )
    items = await list_items(db, user_id=user_id, dataset_id=dataset_id)
    classes = await list_classes(db, user_id=user_id, dataset_id=dataset_id)
    if not items:
        raise HTTPException(status_code=400, detail="At least one dataset item is required.")
    if not classes:
        raise HTTPException(status_code=400, detail="At least one defect class is required.")

    for item in items:
        if item.annotation_format != "yolo":
            raise HTTPException(
                status_code=400, detail="Only YOLO-format annotations are supported."
            )
        for annotation in item.annotations_json:
            if annotation.get("class_id") not in {c.class_id for c in classes}:
                raise HTTPException(
                    status_code=400,
                    detail="The dataset contains an annotation for an unknown class.",
                )

    group_keys: dict[str, str] = {}
    counts = {"train": 0, "validation": 0, "test": 0}
    for item in items:
        key = item.sequence_key or item.checksum
        split = group_keys.get(key)
        if split is None:
            split = _split_for_key(key, seed, train_ratio, validation_ratio)
            group_keys[key] = split
        item.split = split
        counts[split] += 1

    manifest = {
        "format": "yolo",
        "seed": seed,
        "ratios": {"train": train_ratio, "validation": validation_ratio, "test": test_ratio},
        "classes": [{"id": c.class_id, "name": c.name} for c in classes],
        "splits": {key: split for key, split in group_keys.items()},
        "item_count": len(items),
    }
    manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    checksum = hashlib.sha256(manifest_bytes).hexdigest()
    entity = CrystalDatasetVersion(
        dataset_id=dataset_id,
        version=version,
        status=DatasetVersionStatus.VALIDATED.value,
        manifest_json=manifest,
        checksum=checksum,
        train_count=counts["train"],
        validation_count=counts["validation"],
        test_count=counts["test"],
        created_by_id=user_id,
    )
    db.add(entity)
    try:
        await db.flush()
        await AuditRepository(db).log(
            "crystal.dataset_version.created",
            user_id=user_id,
            resource_type="crystal_dataset_version",
            resource_id=entity.id,
        )
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail=f"Dataset version '{version}' already exists."
        ) from exc


async def publish_version(
    db: AsyncSession, *, user_id: str, version_id: str
) -> CrystalDatasetVersion:
    entity = await db.get(CrystalDatasetVersion, version_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Dataset version not found.")
    dataset = await get_dataset(db, user_id=user_id, dataset_id=entity.dataset_id)
    await authorize_project(db, user_id, dataset.project_id, editor=True)
    entity.status = DatasetVersionStatus.PUBLISHED.value
    entity.published_by_id = user_id
    entity.published_at = datetime.now(UTC)
    await db.flush()
    await AuditRepository(db).log(
        "crystal.dataset_version.published",
        user_id=user_id,
        resource_type="crystal_dataset_version",
        resource_id=entity.id,
    )
    await db.commit()
    await db.refresh(entity)
    return entity
