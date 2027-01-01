"""Service layer for Crystal model registry."""

import asyncio
import contextlib
import hashlib
import logging
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.model_registry import repository
from backend.modules.crystal.model_registry.conversion import convert_yolo_checkpoint
from backend.modules.crystal.model_registry.models import (
    CrystalModel,
    CrystalModelVersion,
    ModelVersionStatus,
)
from backend.modules.crystal.model_registry.schemas import (
    SUPPORTED_MODEL_TASK_TYPES,
    ModelTaskType,
    parse_model_inference_metadata,
    parse_training_provenance,
)
from backend.modules.crystal.model_registry.validation import (
    MAX_ARTIFACT_BYTES,
    ArtifactValidationResult,
    validate_onnx_artifact_isolated,
    validate_upload_filename,
)
from backend.modules.crystal.permissions import authorize_crystal_operator

_SAFE_STORAGE_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
logger = logging.getLogger(__name__)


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


async def _store_artifact(storage_key: str, content: bytes) -> None:
    _validate_storage_key(storage_key)
    storage = ObjectStorage()
    await storage.upload_bytes(
        object_key=storage_key,
        body=content,
        content_type="application/octet-stream",
        cache_control="private, max-age=3600",
    )


async def _delete_artifact(storage_key: str) -> None:
    _validate_storage_key(storage_key)
    storage = ObjectStorage()
    await storage.delete_object(storage_key)


async def _load_artifact(storage_key: str) -> bytes:
    _validate_storage_key(storage_key)
    storage = ObjectStorage()
    return await storage.download_bytes(storage_key)


async def load_model_artifact(storage_key: str) -> bytes:
    """Load a registered artifact for an authenticated runtime delivery endpoint."""

    return await _load_artifact(storage_key)


async def create_model(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    name: str,
    task_type: ModelTaskType,
    description: str | None,
    license: dict | None = None,
    commit: bool = True,
) -> CrystalModel:
    if task_type not in SUPPORTED_MODEL_TASK_TYPES:
        raise HTTPException(status_code=422, detail="Unsupported model task type.")
    await authorize_crystal_operator(db, user_id, editor=True)
    try:
        model = await repository.create_model(
            db,
            name=name,
            task_type=task_type,
            description=description,
            license_json=license or {},
            created_by_id=user_id,
        )
        if commit:
            await db.commit()
        return model
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Model '{name}' already exists.",
        ) from exc


async def list_models(db: AsyncSession, *, user_id: str) -> list[CrystalModel]:
    await authorize_crystal_operator(db, user_id)
    return await repository.list_models(db)


async def get_model(
    db: AsyncSession, *, user_id: str, model_id: str, editor: bool = False
) -> CrystalModel:
    await authorize_crystal_operator(db, user_id, editor=editor)
    model = await repository.get_model(db, model_id)
    if model is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found.")
    return model


async def delete_model(db: AsyncSession, *, user_id: str, model_id: str) -> None:
    await authorize_crystal_operator(db, user_id, editor=True)
    model = await repository.get_model(db, model_id)
    if model is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found.")
    storage_keys: list[str] = []
    for version in model.versions:
        for storage_key in (
            version.storage_key,
            version.conversion_source_key,
            version.checkpoint_storage_key,
        ):
            if storage_key and storage_key not in storage_keys:
                storage_keys.append(storage_key)
    try:
        await repository.delete_model(db, model)
        await AuditRepository(db).log(
            "crystal.model.deleted",
            user_id=user_id,
            resource_type="crystal_model",
            resource_id=model.id,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Model versions are referenced by recipes and the model cannot be deleted.",
        ) from exc
    for storage_key in storage_keys:
        with contextlib.suppress(Exception):
            await _delete_artifact(storage_key)


async def delete_model_version(db: AsyncSession, *, user_id: str, version_id: str) -> None:
    entity = await _get_authorized_version(db, user_id=user_id, version_id=version_id, editor=True)
    storage_keys: list[str] = []
    for storage_key in (
        entity.storage_key,
        entity.conversion_source_key,
        entity.checkpoint_storage_key,
    ):
        if storage_key and storage_key not in storage_keys:
            storage_keys.append(storage_key)
    try:
        await repository.delete_version(db, entity)
        await AuditRepository(db).log(
            "crystal.model_version.deleted",
            user_id=user_id,
            resource_type="crystal_model_version",
            resource_id=version_id,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Model version is referenced by a recipe and cannot be deleted.",
        ) from exc
    for storage_key in storage_keys:
        with contextlib.suppress(Exception):
            await _delete_artifact(storage_key)


async def _prepare_upload_metadata(content: bytes, metadata: dict, *, task: str) -> dict:
    try:
        if metadata.get("task", task) != task:
            raise ValueError("Artifact task must match the registered model task.")
        metadata = {**metadata, "task": task}
        if task in {"anomaly", "classification", "segmentation"} and "signature" not in metadata:
            result = await asyncio.to_thread(
                validate_onnx_artifact_isolated, content, metadata=metadata, infer_signature=True
            )
            if not result.valid or not result.details:
                raise ValueError(result.error or "Cannot discover artifact signature.")
            metadata = result.details["metadata"]
        return parse_model_inference_metadata(
            metadata, allow_mock=settings.CRYSTAL_ALLOW_MOCK_INFERENCE
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


async def _prepare_model_upload_metadata(
    content: bytes,
    metadata: dict,
    *,
    task: str,
    model_format: str,
    commit: bool,
) -> dict:
    if model_format != "pt":
        return await _prepare_upload_metadata(content, metadata, task=task)
    if not commit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="YOLO checkpoint conversion requires a committed model version.",
        )
    if task not in {"object_detection", "classification"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="YOLO checkpoints support object detection or classification models.",
        )
    if metadata.get("task", task) != task:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Artifact task must match the registered model task.",
        )
    return {**metadata, "task": task}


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
    provenance_json: dict | None = None,
    commit: bool = True,
) -> CrystalModelVersion:
    model = await get_model(db, user_id=user_id, model_id=model_id, editor=True)
    normalized_format = model_format.lower()
    try:
        _validate_storage_component(model.id, label="model identifier")
        _validate_storage_component(version, label="model version", max_length=64)
        validate_upload_filename(filename, normalized_format)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if provenance_json is not None:
        try:
            provenance_json = parse_training_provenance(provenance_json)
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

    task_type = getattr(model, "task_type", "object_detection")
    metadata_json = await _prepare_model_upload_metadata(
        content,
        metadata_json,
        task=task_type,
        model_format=normalized_format,
        commit=commit,
    )

    checksum = hashlib.sha256(content).hexdigest()
    is_checkpoint = normalized_format == "pt"
    storage_key = f"crystal/models/{model.id}/{version}/{uuid4()}.onnx"
    # Retain the trainable checkpoint permanently. The same key is used as the
    # conversion source so the .pt is stored once and kept after conversion.
    checkpoint_key = (
        f"crystal/models/{model.id}/checkpoints/{uuid4()}.pt" if is_checkpoint else None
    )
    source_key = checkpoint_key
    try:
        await _store_artifact(source_key or storage_key, content)
        entity = await repository.create_version(
            db,
            model_id=model.id,
            version=version,
            model_format="onnx" if is_checkpoint else normalized_format,
            storage_key=storage_key,
            checksum=checksum,
            metadata_json=metadata_json,
            provenance_json=provenance_json,
            created_by_id=user_id,
            status=(
                ModelVersionStatus.CONVERTING.value
                if is_checkpoint
                else ModelVersionStatus.UPLOADED.value
            ),
            conversion_source_key=source_key,
            checkpoint_storage_key=checkpoint_key,
            checkpoint_checksum=checksum if is_checkpoint else None,
            checkpoint_size_bytes=len(content) if is_checkpoint else None,
            checkpoint_format="ultralytics.pt" if is_checkpoint else None,
            checkpoint_metadata_json=(
                {
                    "filename": filename,
                    "uploaded_at": datetime.now(UTC).isoformat(),
                    "uploaded_by_id": user_id,
                    "inspection_status": "pending",
                    "task": task_type,
                    "provenance": "user_upload",
                }
                if is_checkpoint
                else {}
            ),
            is_inference_only=not is_checkpoint,
        )
        if commit:
            await db.commit()
        return entity
    except IntegrityError as exc:
        await db.rollback()
        await _delete_artifact(source_key or storage_key)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Version '{version}' already exists for this model.",
        ) from exc
    except Exception:
        await db.rollback()
        await _delete_artifact(source_key or storage_key)
        raise


async def queue_model_conversion(db: AsyncSession, version: CrystalModelVersion) -> None:
    source_key = version.conversion_source_key
    if version.status != ModelVersionStatus.CONVERTING.value or not source_key:
        return
    from backend.workers.dev_worker_supervisor import signal_worker_start  # noqa: PLC0415
    from backend.workers.tasks import convert_crystal_model_checkpoint_task  # noqa: PLC0415

    try:
        try:
            await signal_worker_start("ai-batch")
        except Exception as exc:
            logger.warning(
                "Unable to signal the ai-batch worker for model conversion error_type=%s",
                type(exc).__name__,
                extra={"event": "model_conversion_worker_start_failed", "version_id": version.id},
            )
        await asyncio.to_thread(
            convert_crystal_model_checkpoint_task.apply_async,  # type: ignore[attr-defined]
            kwargs={"version_id": version.id},
            task_id=f"model-conversion-{version.id}",
        )
    except Exception as exc:
        await db.rollback()
        current = await repository.get_version(db, version.id)
        if current and current.status == ModelVersionStatus.CONVERTING.value:
            await repository.finish_conversion(
                db,
                version=current,
                source_key=source_key,
                status=ModelVersionStatus.CONVERSION_FAILED.value,
                validation_error="Could not queue checkpoint conversion. Upload the file again.",
            )
            await db.commit()
        try:
            await _delete_artifact(source_key)
        except Exception as cleanup_error:
            logger.warning(
                "Could not clean unqueued model checkpoint version_id=%s error_type=%s",
                version.id,
                type(cleanup_error).__name__,
                extra={"event": "model_conversion_source_cleanup_failed", "version_id": version.id},
            )
        logger.exception(
            "Unable to queue model checkpoint conversion version_id=%s",
            version.id,
            extra={"event": "model_conversion_enqueue_failed", "version_id": version.id},
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not queue checkpoint conversion. Try uploading again.",
        ) from exc


async def convert_model_version(  # noqa: C901 - conversion and compensation states
    db: AsyncSession, *, version_id: str
) -> None:
    version = await repository.get_version(db, version_id)
    if (
        version is None
        or version.status != ModelVersionStatus.CONVERTING.value
        or not version.conversion_source_key
    ):
        return
    source_key = version.conversion_source_key
    output_written = False
    converted_storage_key: str | None = None
    # On success the source is retained as the trainable checkpoint.
    # On failure the source is cleaned up (no deployable artifact was produced).
    cleanup_source = False
    try:
        checkpoint = await _load_artifact(source_key)
        if hashlib.sha256(checkpoint).hexdigest() != version.checksum:
            raise ValueError("Uploaded checkpoint checksum mismatch.")
        inspection: dict = {}
        converted = await asyncio.to_thread(
            convert_yolo_checkpoint,
            checkpoint,
            task_type=version.model.task_type,
            inspection=inspection,
        )
        metadata = await _prepare_upload_metadata(
            converted, version.metadata_json, task=version.model.task_type
        )
        validation = await asyncio.to_thread(
            validate_onnx_artifact_isolated, converted, metadata=metadata
        )
        if not validation.valid:
            raise ValueError(validation.error or "Converted ONNX artifact is invalid.")
        converted_storage_key = (
            f"crystal/models/{version.model_id}/{version.version}/{uuid4()}.onnx"
        )
        await _store_artifact(converted_storage_key, converted)
        output_written = True
        updated = await repository.finish_conversion(
            db,
            version=version,
            source_key=source_key,
            status=ModelVersionStatus.UPLOADED.value,
            checksum=hashlib.sha256(converted).hexdigest(),
            metadata_json=metadata,
            storage_key=converted_storage_key,
            checkpoint_checksum=version.checksum,
            checkpoint_size_bytes=len(checkpoint),
            checkpoint_format="ultralytics.pt",
            checkpoint_metadata_json={
                **(version.checkpoint_metadata_json or {}),
                **inspection,
                "task": version.model.task_type,
                "provenance": "user_upload",
                "source_model_version_id": None,
                "converted_at": datetime.now(UTC).isoformat(),
                "conversion_validated": True,
            },
        )
        if updated is None:
            await db.rollback()
            await _delete_artifact(converted_storage_key)
            output_written = False
            cleanup_source = True
            return
        await db.commit()
        # Source is retained as the checkpoint — do not clean it up.
        cleanup_source = False
    except Exception:
        await db.rollback()
        current = await repository.get_version(db, version_id)
        if (
            current
            and current.status != ModelVersionStatus.CONVERTING.value
            and getattr(current, "checkpoint_storage_key", None) == source_key
        ):
            # A failed commit response may follow a successful commit. Preserve
            # artifacts now owned by the persisted version.
            return
        cleanup_source = True
        if current and current.status == ModelVersionStatus.CONVERTING.value:
            await repository.finish_conversion(
                db,
                version=current,
                source_key=source_key,
                status=ModelVersionStatus.CONVERSION_FAILED.value,
                validation_error=(
                    "Could not convert this checkpoint. Verify it is a supported Ultralytics "
                    "YOLO model for this task."
                ),
            )
            await db.commit()
        if output_written and converted_storage_key is not None:
            await _delete_artifact(converted_storage_key)
        logger.exception(
            "Model checkpoint conversion failed version_id=%s",
            version_id,
            extra={"event": "model_conversion_failed", "version_id": version_id},
        )
    finally:
        if cleanup_source:
            try:
                await _delete_artifact(source_key)
            except Exception as exc:
                logger.warning(
                    "Could not clean staged model checkpoint version_id=%s error_type=%s",
                    version_id,
                    type(exc).__name__,
                    extra={
                        "event": "model_conversion_source_cleanup_failed",
                        "version_id": version_id,
                    },
                )


async def list_model_versions(
    db: AsyncSession, *, user_id: str, model_id: str
) -> list[CrystalModelVersion]:
    model = await get_model(db, user_id=user_id, model_id=model_id)
    return await repository.list_versions(db, model.id)


async def _get_authorized_version(
    db: AsyncSession, *, user_id: str, version_id: str, editor: bool = False
) -> CrystalModelVersion:
    await authorize_crystal_operator(db, user_id, editor=editor)
    entity = await repository.get_version(db, version_id)
    if entity is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Model version not found."
        )
    return entity


async def _update_version_status(db: AsyncSession, entity: CrystalModelVersion, **values):
    try:
        return await repository.update_version_status(db, entity, **values)
    except repository.ModelVersionConflict as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail="Model version changed; refresh and retry."
        ) from exc


def _validation_lease_expired(entity: CrystalModelVersion) -> bool:
    updated_at = getattr(entity, "updated_at", None)
    if updated_at is None:
        return True
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    return datetime.now(UTC) - updated_at >= timedelta(
        seconds=settings.CRYSTAL_MODEL_VALIDATION_LEASE_SECONDS
    )


async def _validate_version_artifact(
    entity: CrystalModelVersion, *, task_type: str | None
) -> ArtifactValidationResult:
    logger.info(
        "Model artifact validation started version_id=%s",
        entity.id,
        extra={"event": "model_validation_started"},
    )
    try:
        artifact_bytes = await _load_artifact(entity.storage_key)
        if hashlib.sha256(artifact_bytes).hexdigest() != entity.checksum:
            logger.warning(
                "Model artifact checksum mismatch version_id=%s",
                entity.id,
                extra={"event": "model_validation_failed", "outcome": "checksum_mismatch"},
            )
            return ArtifactValidationResult(valid=False, error="Model artifact checksum mismatch.")
        if task_type is not None:
            entity.metadata_json = await _prepare_upload_metadata(
                artifact_bytes, entity.metadata_json, task=task_type
            )
        result = await asyncio.to_thread(
            validate_onnx_artifact_isolated, artifact_bytes, metadata=entity.metadata_json
        )
        if result.valid:
            logger.info(
                "Model artifact validated version_id=%s",
                entity.id,
                extra={"event": "model_validation_succeeded", "outcome": "success"},
            )
        else:
            logger.warning(
                "Model artifact rejected version_id=%s error=%s",
                entity.id,
                result.error,
                extra={"event": "model_validation_failed", "outcome": "rejected"},
            )
        return result
    except HTTPException as exc:
        logger.warning(
            "Model artifact validation rejected version_id=%s error=%s",
            entity.id,
            exc.detail,
            extra={"event": "model_validation_failed", "outcome": "rejected"},
        )
        return ArtifactValidationResult(valid=False, error=str(exc.detail))
    except Exception as exc:
        logger.exception(
            "Model artifact validation error version_id=%s",
            entity.id,
            extra={"event": "model_validation_failed", "error_type": type(exc).__name__},
        )
        return ArtifactValidationResult(
            valid=False, error=f"Model artifact validation unavailable: {exc}"[:500]
        )


async def validate_model_version(
    db: AsyncSession, *, user_id: str, version_id: str, commit: bool = True
) -> CrystalModelVersion:
    """Validate a version, optionally leaving transaction ownership to its caller."""
    entity = await _get_authorized_version(db, user_id=user_id, version_id=version_id, editor=True)
    # Capture the task before any status UPDATE ... RETURNING with
    # populate_existing expires the selectin-loaded model relationship;
    # accessing entity.model afterwards would trigger a sync lazy load.
    model = getattr(entity, "model", None)
    task_type = model.task_type if model is not None else None
    if entity.status == ModelVersionStatus.VALIDATING.value and _validation_lease_expired(entity):
        entity = await _update_version_status(
            db,
            entity,
            status=ModelVersionStatus.UPLOADED.value,
            validation_error="Model artifact validation was interrupted; retry validation.",
        )
        if commit:
            await db.commit()
    if entity.status not in {ModelVersionStatus.UPLOADED.value, ModelVersionStatus.REJECTED.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot validate version in '{entity.status}' state.",
        )

    await _update_version_status(
        db, entity, status=ModelVersionStatus.VALIDATING.value, validation_error=None
    )
    if commit:
        await db.commit()

    result = await _validate_version_artifact(entity, task_type=task_type)

    if result.valid:
        updated = await _update_version_status(
            db, entity, status=ModelVersionStatus.READY.value, validation_error=None
        )
    else:
        updated = await _update_version_status(
            db, entity, status=ModelVersionStatus.REJECTED.value, validation_error=result.error
        )
    if commit:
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
    from backend.modules.crystal.evaluation import service as evaluation_service  # noqa: PLC0415

    evaluation_service.require_evaluation_for_approval(entity)

    updated = await _update_version_status(
        db,
        entity,
        status=ModelVersionStatus.APPROVED.value,
        approved_by_id=user_id,
        approved_at=datetime.now(UTC),
    )
    await db.commit()
    return updated


async def get_model_version_evaluation_entity(
    db: AsyncSession, *, user_id: str, version_id: str
) -> CrystalModelVersion:
    """Resolve a readable model version for evaluation-evidence retrieval."""
    return await _get_authorized_version(db, user_id=user_id, version_id=version_id)


async def archive_model_version(
    db: AsyncSession, *, user_id: str, version_id: str
) -> CrystalModelVersion:
    entity = await _get_authorized_version(db, user_id=user_id, version_id=version_id, editor=True)
    if entity.status not in {ModelVersionStatus.READY.value, ModelVersionStatus.APPROVED.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only 'ready' or 'approved' model versions can be archived.",
        )

    updated = await _update_version_status(db, entity, status=ModelVersionStatus.ARCHIVED.value)
    await db.commit()
    return updated


async def discard_uncommitted_artifact(storage_key: str) -> None:
    """Compensate an artifact upload whose owning database transaction rolled back."""
    await _delete_artifact(storage_key)
