"""Service layer for Crystal model registry."""

import contextlib
import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.model_registry import repository
from backend.modules.crystal.model_registry.models import (
    CrystalModel,
    CrystalModelVersion,
    ModelVersionStatus,
)
from backend.modules.crystal.model_registry.schemas import parse_model_inference_metadata
from backend.modules.crystal.model_registry.validation import (
    MAX_ARTIFACT_BYTES,
    validate_onnx_artifact_isolated,
    validate_upload_filename,
)
from backend.modules.crystal.permissions import accessible_projects, authorize_project

_LOCAL_FALLBACK_DIR = Path(settings.STORAGE_LOCAL_ROOT) / "crystal-model-artifacts"
_SAFE_STORAGE_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


async def _accessible_project_ids(db: AsyncSession, user_id: str) -> list[str]:
    project_ids: list[str] = []
    offset = 0
    while True:
        projects, total = await accessible_projects(db, user_id, limit=100, offset=offset)
        project_ids.extend(project.id for project in projects)
        if not projects or len(project_ids) >= total:
            return project_ids
        offset += len(projects)


def _validate_storage_component(value: str, *, label: str, max_length: int = 128) -> None:
    if (
        not value
        or len(value) > max_length
        or ".." in value
        or _SAFE_STORAGE_COMPONENT.fullmatch(value) is None
    ):
        raise ValueError(f"Invalid {label} for storage.")


def _validate_storage_key(storage_key: str) -> None:
    if (
        not storage_key
        or storage_key.startswith("/")
        or "\\" in storage_key
        or "\x00" in storage_key
        or any(part in {"", ".", ".."} for part in storage_key.split("/"))
    ):
        raise ValueError("Invalid storage key.")


def _local_artifact_path(storage_key: str) -> Path:
    _validate_storage_key(storage_key)
    root = _LOCAL_FALLBACK_DIR.resolve()
    target = (root / storage_key).resolve()
    if root not in target.parents:
        raise ValueError("Invalid storage key.")
    return target


async def _store_artifact(storage_key: str, content: bytes) -> None:
    _validate_storage_key(storage_key)
    storage = ObjectStorage()
    if storage.is_configured:
        await storage.upload_bytes(
            object_key=storage_key,
            body=content,
            content_type="application/octet-stream",
            cache_control="private, max-age=3600",
        )
        return
    target = _local_artifact_path(storage_key)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


async def _delete_artifact(storage_key: str) -> None:
    _validate_storage_key(storage_key)
    storage = ObjectStorage()
    if storage.is_configured:
        await storage.delete_object(storage_key)
        return
    target = _local_artifact_path(storage_key)
    with contextlib.suppress(FileNotFoundError):
        target.unlink()


async def _load_artifact(storage_key: str) -> bytes:
    _validate_storage_key(storage_key)
    storage = ObjectStorage()
    if storage.is_configured:
        return await storage.download_bytes(storage_key)
    target = _local_artifact_path(storage_key)
    if not target.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Model artifact not found in storage."
        )
    return target.read_bytes()


async def create_model(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    name: str,
    task_type: str,
    description: str | None,
    license: dict | None = None,
) -> CrystalModel:
    await authorize_project(db, user_id, project_id, editor=True)
    try:
        model = await repository.create_model(
            db,
            project_id=project_id,
            name=name,
            task_type=task_type,
            description=description,
            license_json=license or {},
            created_by_id=user_id,
        )
        await db.commit()
        return model
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Model '{name}' already exists in project.",
        ) from exc


async def list_models(
    db: AsyncSession, *, user_id: str, project_id: str | None = None
) -> list[CrystalModel]:
    if project_id is not None:
        await authorize_project(db, user_id, project_id)
        return await repository.list_models_for_projects(db, [project_id])

    project_ids = await _accessible_project_ids(db, user_id)
    return await repository.list_models_for_projects(db, project_ids)


async def get_model(
    db: AsyncSession, *, user_id: str, model_id: str, editor: bool = False
) -> CrystalModel:
    model = await repository.get_model(db, model_id)
    if model is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found.")
    await authorize_project(db, user_id, model.project_id, editor=editor)
    return model


async def upload_model_version(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    model_id: str,
    version: str,
    model_format: str,
    filename: str,
    content: bytes,
    metadata_json: dict,
) -> CrystalModelVersion:
    model = await get_model(db, user_id=user_id, model_id=model_id, editor=True)
    try:
        _validate_storage_component(model.project_id, label="project identifier")
        _validate_storage_component(model.id, label="model identifier")
        _validate_storage_component(version, label="model version", max_length=64)
        validate_upload_filename(filename, model_format)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        metadata_json = parse_model_inference_metadata(
            metadata_json,
            allow_mock=settings.CRYSTAL_ALLOW_MOCK_INFERENCE,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded artifact is empty."
        )
    max_bytes = min(settings.STORAGE_MAX_OBJECT_BYTES, MAX_ARTIFACT_BYTES)
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Uploaded artifact exceeds the maximum allowed size.",
        )

    checksum = hashlib.sha256(content).hexdigest()
    storage_key = f"crystal/models/{model.project_id}/{model.id}/{version}/{uuid4()}.onnx"
    try:
        await _store_artifact(storage_key, content)
        entity = await repository.create_version(
            db,
            model_id=model.id,
            version=version,
            model_format=model_format.lower(),
            storage_key=storage_key,
            checksum=checksum,
            metadata_json=metadata_json,
            created_by_id=user_id,
        )
        await db.commit()
        return entity
    except IntegrityError as exc:
        await db.rollback()
        await _delete_artifact(storage_key)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Version '{version}' already exists for this model.",
        ) from exc
    except Exception:
        await db.rollback()
        await _delete_artifact(storage_key)
        raise


async def list_model_versions(
    db: AsyncSession, *, user_id: str, model_id: str
) -> list[CrystalModelVersion]:
    model = await get_model(db, user_id=user_id, model_id=model_id)
    return await repository.list_versions(db, model.id)


async def _get_authorized_version(
    db: AsyncSession, *, user_id: str, version_id: str, editor: bool = False
) -> CrystalModelVersion:
    entity = await repository.get_version(db, version_id)
    if entity is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Model version not found."
        )
    await authorize_project(db, user_id, entity.model.project_id, editor=editor)
    return entity


async def validate_model_version(
    db: AsyncSession, *, user_id: str, version_id: str
) -> CrystalModelVersion:
    entity = await _get_authorized_version(db, user_id=user_id, version_id=version_id, editor=True)
    if entity.status not in {ModelVersionStatus.UPLOADED.value, ModelVersionStatus.REJECTED.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot validate version in '{entity.status}' state.",
        )

    await repository.update_version_status(
        db, entity, status=ModelVersionStatus.VALIDATING.value, validation_error=None
    )
    await db.commit()

    artifact_bytes = await _load_artifact(entity.storage_key)
    result = validate_onnx_artifact_isolated(artifact_bytes)

    if result.valid:
        updated = await repository.update_version_status(
            db, entity, status=ModelVersionStatus.READY.value, validation_error=None
        )
    else:
        updated = await repository.update_version_status(
            db, entity, status=ModelVersionStatus.REJECTED.value, validation_error=result.error
        )
    await db.commit()
    return updated


async def approve_model_version(
    db: AsyncSession, *, user_id: str, version_id: str
) -> CrystalModelVersion:
    entity = await _get_authorized_version(db, user_id=user_id, version_id=version_id, editor=True)
    if entity.status != ModelVersionStatus.READY.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only 'ready' model versions can be approved.",
        )

    updated = await repository.update_version_status(
        db,
        entity,
        status=ModelVersionStatus.APPROVED.value,
        approved_by_id=user_id,
        approved_at=datetime.now(UTC),
    )
    await db.commit()
    return updated


async def archive_model_version(
    db: AsyncSession, *, user_id: str, version_id: str
) -> CrystalModelVersion:
    entity = await _get_authorized_version(db, user_id=user_id, version_id=version_id, editor=True)
    if entity.status not in {ModelVersionStatus.READY.value, ModelVersionStatus.APPROVED.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only 'ready' or 'approved' model versions can be archived.",
        )

    updated = await repository.update_version_status(
        db, entity, status=ModelVersionStatus.ARCHIVED.value
    )
    await db.commit()
    return updated
