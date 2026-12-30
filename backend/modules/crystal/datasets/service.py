import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.core.storage import ObjectStorage
from backend.modules.crystal.datasets.models import (
    CrystalDataset,
    CrystalDatasetClass,
    CrystalDatasetItem,
    CrystalDatasetVersion,
    DatasetVersionStatus,
)
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.relations import require_inspection
from backend.modules.crystal.repository import workspace_get, workspace_select

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


def _is_valid_storage_key(storage_key: str) -> bool:
    return (
        bool(storage_key)
        and not storage_key.startswith("/")
        and "\\" not in storage_key
        and "\x00" not in storage_key
        and all(part not in {"", ".", ".."} for part in storage_key.split("/"))
    )


def _collect_storage_key(keys: set[str], storage_key: object, dataset_id: str) -> None:
    if not isinstance(storage_key, str) or not _is_valid_storage_key(storage_key):
        return
    if storage_key.startswith(f"crystal/datasets/{dataset_id}/") or storage_key.startswith(
        "crystal/datasets/imports/"
    ):
        keys.add(storage_key)


def _collect_annotation_keys(keys: set[str], annotations: object, dataset_id: str) -> None:
    if not isinstance(annotations, list):
        return
    for annotation in annotations:
        if not isinstance(annotation, dict):
            continue
        mask = annotation.get("mask")
        if isinstance(mask, dict):
            _collect_storage_key(keys, mask.get("storage_key"), dataset_id)


def _dataset_storage_keys(
    dataset_id: str,
    items: list[CrystalDatasetItem],
    versions: list[CrystalDatasetVersion],
) -> set[str]:
    keys: set[str] = set()
    for item in items:
        _collect_storage_key(keys, item.storage_key, dataset_id)
        _collect_annotation_keys(keys, item.annotations_json, dataset_id)
    for version in versions:
        manifest = version.manifest_json
        if not isinstance(manifest, dict):
            continue
        entries = manifest.get("items")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            _collect_storage_key(keys, entry.get("storage_key"), dataset_id)
            _collect_annotation_keys(keys, entry.get("annotations"), dataset_id)
    return keys


async def _put(storage_key: str, content: bytes, content_type: str) -> None:
    if not _is_valid_storage_key(storage_key):
        raise ValueError("Invalid dataset storage key.")
    storage = ObjectStorage()
    await storage.upload_bytes(
        object_key=storage_key,
        body=content,
        content_type=content_type,
        cache_control="private, max-age=3600",
    )


async def list_datasets(db: AsyncSession, *, user_id: str) -> list[CrystalDataset]:
    await authorize_crystal_operator(db, user_id)
    stmt = workspace_select(CrystalDataset).order_by(CrystalDataset.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


async def create_dataset(
    db: AsyncSession,
    *,
    user_id: str,
    name: str,
    description: str | None,
    license: dict | None = None,
) -> CrystalDataset:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = CrystalDataset(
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
        raise HTTPException(status_code=409, detail=f"Dataset '{name}' already exists.") from exc


async def get_dataset(db: AsyncSession, *, user_id: str, dataset_id: str) -> CrystalDataset:
    await authorize_crystal_operator(db, user_id)
    entity = await workspace_get(db, CrystalDataset, dataset_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return entity


async def delete_dataset(db: AsyncSession, *, user_id: str, dataset_id: str) -> None:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await workspace_get(db, CrystalDataset, dataset_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    items = list(
        (
            await db.execute(
                workspace_select(CrystalDatasetItem).where(
                    CrystalDatasetItem.dataset_id == dataset_id
                )
            )
        )
        .scalars()
        .all()
    )
    versions = list(
        (
            await db.execute(
                workspace_select(CrystalDatasetVersion).where(
                    CrystalDatasetVersion.dataset_id == dataset_id
                )
            )
        )
        .scalars()
        .all()
    )
    storage_keys = _dataset_storage_keys(dataset_id, items, versions)
    try:
        await db.delete(entity)
        await AuditRepository(db).log(
            "crystal.dataset.deleted",
            user_id=user_id,
            resource_type="crystal_dataset",
            resource_id=dataset_id,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Dataset is referenced by training jobs and cannot be deleted.",
        ) from exc
    storage = ObjectStorage()
    for storage_key in sorted(storage_keys):
        await storage.delete_object(storage_key)


async def list_classes(
    db: AsyncSession, *, user_id: str, dataset_id: str
) -> list[CrystalDatasetClass]:
    await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    result = await db.execute(
        workspace_select(CrystalDatasetClass)
        .where(CrystalDatasetClass.dataset_id == dataset_id)
        .order_by(CrystalDatasetClass.class_id)
    )
    return list(result.scalars().all())


async def add_class(
    db: AsyncSession, *, user_id: str, dataset_id: str, class_id: int, name: str, color: str | None
) -> CrystalDatasetClass:
    await authorize_crystal_operator(db, user_id, editor=True)
    await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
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
        workspace_select(CrystalDatasetItem)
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
    await authorize_crystal_operator(db, user_id, editor=True)
    await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    await require_inspection(db, inspection_id)
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXTENSIONS or not content:
        raise HTTPException(
            status_code=400, detail="Dataset items require a supported, non-empty image."
        )
    for annotation in annotations:
        if not isinstance(annotation, dict):
            raise HTTPException(status_code=400, detail="Dataset annotations must be objects.")
        if set(("class_id", "x", "y", "width", "height")) - set(annotation):
            raise HTTPException(
                status_code=400, detail="Dataset annotation is missing required fields."
            )
        if not all(isinstance(annotation[k], (int, float)) for k in ("x", "y", "width", "height")):
            raise HTTPException(
                status_code=400, detail="Dataset annotation bounds must be numeric."
            )
        if not (
            0 <= annotation["x"] <= 1
            and 0 <= annotation["y"] <= 1
            and 0 < annotation["width"] <= 1
            and 0 < annotation["height"] <= 1
        ):
            raise HTTPException(
                status_code=400,
                detail="Dataset annotation bounds are outside normalized YOLO limits.",
            )
    class_ids = {
        row.class_id for row in await list_classes(db, user_id=user_id, dataset_id=dataset_id)
    }
    for annotation in annotations:
        if annotation["class_id"] not in class_ids:
            raise HTTPException(
                status_code=400, detail=f"Invalid class ID in annotation: {annotation['class_id']}"
            )
    checksum = hashlib.sha256(content).hexdigest()
    storage_key = f"crystal/datasets/{dataset_id}/{uuid4()}{suffix}"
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
        workspace_select(CrystalDatasetVersion)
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


async def create_version(  # noqa: PLR0913, C901, PLR0912
    db: AsyncSession,
    *,
    user_id: str,
    dataset_id: str,
    version: str,
    train_ratio: float,
    validation_ratio: float,
    test_ratio: float,
    seed: int,
    split_policy: str = "group_hash",
) -> CrystalDatasetVersion:
    await authorize_crystal_operator(db, user_id, editor=True)
    await get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    if split_policy not in {"group_hash", "preserve_source"}:
        raise HTTPException(status_code=422, detail="Invalid split policy.")
    if abs(train_ratio + validation_ratio + test_ratio - 1.0) > RATIO_TOLERANCE:
        raise HTTPException(
            status_code=400, detail="Train, validation and test ratios must sum to 1."
        )
    items = await list_items(db, user_id=user_id, dataset_id=dataset_id)
    classes = await list_classes(db, user_id=user_id, dataset_id=dataset_id)
    classes = sorted(classes, key=lambda item: item.class_id)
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
            if not isinstance(annotation, dict):
                raise HTTPException(status_code=400, detail="Dataset annotations must be objects.")
            if set(("class_id", "x", "y", "width", "height")) - set(annotation):
                raise HTTPException(
                    status_code=400, detail="Dataset annotation is missing required fields."
                )

    group_keys: dict[str, str] = {}
    counts = {"train": 0, "validation": 0, "test": 0}
    for item in items:
        key = item.sequence_key or item.checksum
        split = group_keys.get(key)
        if split is None:
            split = (
                item.split
                if split_policy == "preserve_source"
                else _split_for_key(key, seed, train_ratio, validation_ratio)
            )
            if split not in counts:
                raise HTTPException(status_code=400, detail="Source split is missing or invalid.")
            group_keys[key] = split
        if split_policy == "preserve_source" and item.split != split:
            raise HTTPException(status_code=400, detail="Source group has conflicting splits.")
        item.split = split
        counts[split] += 1

    if any(counts[split] == 0 for split in ("train", "validation", "test")):
        raise HTTPException(
            status_code=400,
            detail="Dataset version requires non-empty train, validation and test partitions.",
        )

    manifest_items = []
    for item in items:
        split = group_keys[item.sequence_key or item.checksum]
        manifest_items.append(
            {
                "item_id": item.id,
                "storage_key": item.storage_key,
                "checksum": item.checksum,
                "content_type": item.content_type,
                "size_bytes": item.size_bytes,
                "sequence_key": item.sequence_key,
                "split": split,
                "annotations": item.annotations_json,
                "annotation_format": item.annotation_format,
            }
        )

    manifest = {
        "format": "yolo",
        "split_policy": split_policy,
        "seed": seed,
        "ratios": {"train": train_ratio, "validation": validation_ratio, "test": test_ratio},
        "classes": [{"id": c.class_id, "name": c.name} for c in classes],
        "splits": {key: split for key, split in group_keys.items()},
        "item_count": len(items),
        "items": manifest_items,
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
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await workspace_get(db, CrystalDatasetVersion, version_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Dataset version not found.")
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


def build_import_snapshot(
    result: object,
    *,
    seed: int = 42,
) -> tuple[dict, str]:
    """Validate and hash a task-distinct dataset import result into an immutable snapshot."""
    from backend.modules.crystal.datasets.importers.contracts import (  # noqa: PLC0415
        DatasetImportResult,
    )
    from backend.modules.crystal.training.dataset_validation import (  # noqa: PLC0415
        validate_training_snapshot,
    )

    if not isinstance(result, DatasetImportResult):
        raise ValueError("Expected a DatasetImportResult instance.")
    manifest = result.to_manifest(seed=seed)
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    checksum = hashlib.sha256(encoded).hexdigest()
    validate_training_snapshot(manifest, checksum)
    return manifest, checksum
