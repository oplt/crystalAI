"""Authorized native ZIP import into immutable managed dataset versions."""

import asyncio
import copy
import hashlib
import json
import tempfile
import zipfile
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.datasets import service
from backend.modules.crystal.datasets.import_archive import extract_archive, image_dimensions
from backend.modules.crystal.datasets.importers import (
    import_anomaly_folder_dataset,
    import_detection_mot_dataset,
)
from backend.modules.crystal.datasets.importers.detection_native import (
    import_coco_dataset,
    import_yolo_dataset,
)
from backend.modules.crystal.datasets.importers.supervised import import_supervised_dataset
from backend.modules.crystal.datasets.importers.visa import import_visa_dataset
from backend.modules.crystal.datasets.models import CrystalDatasetVersion, DatasetVersionStatus
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.training.dataset_validation import validate_training_snapshot

NativeFormat = Literal["mvtec", "visa", "mot", "coco", "yolo", "classification", "segmentation"]


def parse_archive(content: bytes, root: Path, source_format: NativeFormat, license_metadata: dict):
    extract_archive(content, root, max_bytes=settings.STORAGE_MAX_OBJECT_BYTES)
    if source_format == "mvtec":
        return import_anomaly_folder_dataset(
            root,
            source_name="uploaded-mvtec",
            product_name="uploaded-mvtec",
            license_metadata=license_metadata,
        )
    if source_format == "mot":
        return import_detection_mot_dataset(
            root, source_name="uploaded-mot", license_metadata=license_metadata
        )
    if source_format == "visa":
        return import_visa_dataset(root, license_metadata=license_metadata)
    if source_format == "coco":
        return import_coco_dataset(root, license_metadata=license_metadata)
    if source_format == "yolo":
        return import_yolo_dataset(root, license_metadata=license_metadata)
    if source_format in {"classification", "segmentation"}:
        return import_supervised_dataset(
            root, segmentation=source_format == "segmentation", license_metadata=license_metadata
        )
    raise ValueError("Unsupported native import format.")


async def _store_manifest_files(root: Path, manifest: dict, prefix: str, staged: list[str]) -> None:
    for index, item in enumerate(manifest["items"]):
        content = (root / item["relative_path"]).read_bytes()
        width, height, content_type = await asyncio.to_thread(image_dimensions, content)
        declared_size = item.get("metadata", {})
        if "width" in declared_size and (declared_size["width"], declared_size["height"]) != (
            width,
            height,
        ):
            raise ValueError("Source image dimensions do not match sequence metadata.")
        key = f"{prefix}/{index}{Path(item['filename']).suffix.lower()}"
        staged.append(key)
        await service._put(key, content, content_type)
        item.update(storage_key=key, width=width, height=height, content_type=content_type)
        for annotation in item["annotations"]:
            mask = annotation.get("mask")
            if not isinstance(mask, dict):
                continue
            mask_bytes = (root / mask["relative_path"]).read_bytes()
            mw, mh, mask_type = await asyncio.to_thread(image_dimensions, mask_bytes)
            if (mw, mh) != (width, height):
                raise ValueError("Mask dimensions do not match the source image.")
            mask_key = f"{prefix}/{index}-mask{Path(mask['relative_path']).suffix.lower()}"
            staged.append(mask_key)
            await service._put(mask_key, mask_bytes, mask_type)
            mask["storage_key"] = mask_key


async def _remove_staged(keys: list[str]) -> None:
    storage = ObjectStorage()
    for key in keys:
        await storage.delete_object(key)


async def import_version(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    dataset_id: str,
    version: str,
    source_format: NativeFormat,
    content: bytes,
    license_metadata: dict,
) -> CrystalDatasetVersion:
    await authorize_crystal_operator(db, user_id, editor=True)
    await service.get_dataset(db, user_id=user_id, dataset_id=dataset_id)
    if len(content) > settings.STORAGE_MAX_OBJECT_BYTES:
        raise HTTPException(status_code=413, detail="Native archive exceeds the upload limit.")
    staged: list[str] = []
    try:
        with tempfile.TemporaryDirectory(prefix="crystal-native-import-") as temporary:
            root = Path(temporary)
            result = await asyncio.to_thread(
                parse_archive, content, root, source_format, license_metadata
            )
            manifest = copy.deepcopy(result.to_manifest())
            manifest["split_policy"] = "preserve_source"
            manifest["source_archive_checksum"] = hashlib.sha256(content).hexdigest()
            await _store_manifest_files(
                root, manifest, f"crystal/datasets/imports/{uuid4()}", staged
            )
            encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
            checksum = hashlib.sha256(encoded).hexdigest()
            validate_training_snapshot(manifest, checksum, require_training_partitions=False)
            entity = CrystalDatasetVersion(
                dataset_id=dataset_id,
                version=version,
                status=DatasetVersionStatus.VALIDATED.value,
                manifest_json=manifest,
                checksum=checksum,
                created_by_id=user_id,
                train_count=manifest["counts"]["train"],
                validation_count=manifest["counts"]["validation"],
                test_count=manifest["counts"]["test"],
            )
            db.add(entity)
            await db.flush()
            await AuditRepository(db).log(
                "crystal.dataset_version.imported",
                user_id=user_id,
                resource_type="crystal_dataset_version",
                resource_id=entity.id,
                metadata={"dataset_id": dataset_id, "source_format": source_format},
            )
    except (Exception, asyncio.CancelledError) as exc:
        await db.rollback()
        await _remove_staged(staged)
        if isinstance(exc, ImportError):
            raise HTTPException(
                status_code=503, detail="Native image validation dependency is unavailable."
            ) from exc
        if isinstance(exc, IntegrityError):
            raise HTTPException(status_code=409, detail="Dataset version already exists.") from exc
        if isinstance(exc, (ValueError, OSError, zipfile.BadZipFile)):
            raise HTTPException(
                status_code=422, detail="Native dataset archive is invalid."
            ) from exc
        raise
    # Do not delete bytes following an ambiguous commit response.
    await db.commit()
    await db.refresh(entity)
    return entity
