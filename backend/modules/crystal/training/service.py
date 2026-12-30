import asyncio
import hashlib
import json
import logging
import re
from datetime import UTC, datetime
from inspect import isawaitable
from time import perf_counter
from typing import Any, cast
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import CursorResult, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.crystal.datasets.models import CrystalDatasetVersion, DatasetVersionStatus
from backend.modules.crystal.model_registry import repository as registry_repository
from backend.modules.crystal.model_registry import service as registry_service
from backend.modules.crystal.model_registry.schemas import (
    parse_model_inference_metadata,
    parse_training_provenance,
)
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.repository import workspace_get, workspace_select
from backend.modules.crystal.service import training_provider_capabilities
from backend.modules.crystal.training import repository as training_repository
from backend.modules.crystal.training.dataset_validation import validate_training_snapshot
from backend.modules.crystal.training.models import (
    CrystalTrainingJob,
    CrystalTrainingOutbox,
    TrainingStatus,
)
from backend.modules.crystal.training.providers import get_training_provider
from backend.modules.crystal.training.schemas import (
    ANOMALY_BASE_MODELS,
    CLASSIFICATION_BASE_MODELS,
    SEGMENTATION_BASE_MODELS,
    AnomalyEvaluation,
    ClassificationEvaluation,
    HeldOutEvaluation,
    SegmentationEvaluation,
    TrainingExecutionLimits,
    ValidatedTrainingConfig,
    normalize_training_config,
)

_MAX_ANOMALY_IMAGE_SIZE = 1024
_MAX_SUPERVISED_IMAGE_SIZE = 512
_MIN_SUPERVISED_CLASSES = 2
_ANOMALY_LEARNING_RATE = 0.001


def _training_task(base_model: str) -> str:
    if base_model in ANOMALY_BASE_MODELS:
        return "anomaly"
    if base_model in CLASSIFICATION_BASE_MODELS:
        return "classification"
    if base_model in SEGMENTATION_BASE_MODELS:
        return "semantic_segmentation"
    return "detection"


def _inference_task(dataset_task: str) -> str:
    return (
        "segmentation"
        if dataset_task == "semantic_segmentation"
        else ("object_detection" if dataset_task == "detection" else dataset_task)
    )


def _validate_supervised_snapshot_choices(manifest: dict, task: str) -> None:
    classes = sorted(manifest.get("classes", []), key=lambda item: item["id"])
    if task == "semantic_segmentation":
        if [item.get("name", "").strip().lower() for item in classes] != ["background", "defect"]:
            raise HTTPException(
                status_code=422,
                detail="Binary segmentation requires background and defect classes.",
            )
        return
    expected = set(range(len(classes)))
    if len(expected) < _MIN_SUPERVISED_CLASSES:
        raise HTTPException(
            status_code=422,
            detail="Classification training requires at least two classes.",
        )
    for split in ("train", "validation", "test"):
        observed = {
            item["annotations"][0]["class_id"]
            for item in manifest.get("items", [])
            if item.get("split") == split and item.get("annotations")
        }
        if observed != expected:
            raise HTTPException(
                status_code=422,
                detail=f"Every classification class must appear in the {split} split.",
            )


logger = logging.getLogger(__name__)


def training_inference_metadata(
    job: Any, metadata: dict | None, *, manifest: dict | None = None
) -> dict:
    manifest = manifest if manifest is not None else job.dataset_snapshot_json
    size = job.config_json.get("image_size", 640)
    dataset_task = manifest.get("task_type", "detection")
    if dataset_task in {"classification", "semantic_segmentation"}:
        expected_task = _inference_task(dataset_task)
        try:
            parsed = parse_model_inference_metadata(metadata or {})
            signature = parsed.get("signature") or {}
            expected_size = [1, 3, size, size]
            if (
                parsed.get("task") != expected_task
                or signature.get("input_shape") != expected_size
                or parsed.get("class_names")
            ):
                raise ValueError("Supervised model signature does not match the dataset.")
            if expected_task == "classification":
                if signature.get("class_names") != [
                    item["name"]
                    for item in sorted(manifest.get("classes", []), key=lambda item: item["id"])
                ]:
                    raise ValueError("Classification class names do not match the dataset.")
            elif signature.get("output_shape") != [1, 1, size, size]:
                raise ValueError(
                    "Segmentation output shape does not match the configured image size."
                )
            return parsed
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if dataset_task != "anomaly":
        return parse_model_inference_metadata(
            {
                "task": "object_detection",
                "input_width": size,
                "input_height": size,
                "class_names": [
                    item["name"]
                    for item in sorted(manifest.get("classes", []), key=lambda item: item["id"])
                ],
                "output_format": "nms_free"
                if job.config_json.get("base_model", "").startswith("yolo26")
                else "yolo_v8",
            }
        )
    try:
        parsed = parse_model_inference_metadata(metadata or {})
        calibration = (parsed.get("signature") or {}).get("calibration") or {}
        if (
            parsed.get("task") != "anomaly"
            or calibration.get("calibration_dataset_checksum") != job.dataset_checksum
            or calibration.get("calibration_dataset_version_id") != job.dataset_version_id
            or calibration.get("preprocessing", {}).get("input_width") != size
            or calibration.get("preprocessing", {}).get("input_height") != size
        ):
            raise ValueError("Anomaly calibration must match the job dataset and image size.")
        return parsed
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def list_jobs(db: AsyncSession, *, user_id: str) -> list[CrystalTrainingJob]:
    await authorize_crystal_operator(db, user_id)
    stmt = workspace_select(CrystalTrainingJob).order_by(CrystalTrainingJob.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


async def get_job(db: AsyncSession, *, user_id: str, job_id: str) -> CrystalTrainingJob:
    await authorize_crystal_operator(db, user_id)
    entity = await workspace_get(db, CrystalTrainingJob, job_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Training job not found.")
    return entity


async def _complete_external_import(  # noqa: C901,PLR0913,PLR0912,PLR0915
    db: AsyncSession,
    *,
    user_id: str,
    job_id: str,
    filename: str,
    content: bytes,
    dataset_checksum: str,
    evaluation: dict[str, Any],
    staged_artifacts: list[str],
    metadata_json: dict[str, Any] | None = None,
    model_name: str | None = None,
    model_id: str | None = None,
    version: str | None = None,
) -> CrystalTrainingJob:
    await authorize_crystal_operator(db, user_id, editor=True)
    job = await workspace_get(db, CrystalTrainingJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Training job not found.")
    if job.provider not in {"external", "kaggle", "colab"}:
        raise HTTPException(
            status_code=409, detail="This training job does not accept external import."
        )
    if job.status not in {TrainingStatus.WAITING_IMPORT.value, TrainingStatus.COMPLETED.value}:
        raise HTTPException(
            status_code=409, detail="Training job is not waiting for external import."
        )
    try:
        validated_config = ValidatedTrainingConfig.model_validate(job.config_json)
    except ValueError as exc:
        raise HTTPException(
            status_code=409, detail="Stored training configuration is invalid."
        ) from exc
    if not job.dataset_checksum or dataset_checksum != job.dataset_checksum:
        raise HTTPException(
            status_code=409, detail="Dataset checksum does not match the training job."
        )
    if job.model_id is not None and model_id not in {None, job.model_id}:
        raise HTTPException(
            status_code=409, detail="Imported model does not match the training job."
        )
    if re.fullmatch(r"[0-9a-f]{64}", dataset_checksum) is None:
        raise HTTPException(
            status_code=422,
            detail="Dataset checksum must be 64 hexadecimal characters.",
        )

    task = _training_task(validated_config.base_model)
    try:
        evaluation_schema = {
            "anomaly": AnomalyEvaluation,
            "classification": ClassificationEvaluation,
            "semantic_segmentation": SegmentationEvaluation,
        }.get(task, HeldOutEvaluation)
        measured = evaluation_schema.model_validate(evaluation).model_dump()
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Held-out evaluation is invalid for this task."
        ) from exc
    quality_gates = (
        validated_config.quality_gates.model_dump(exclude_none=True)
        if validated_config.quality_gates
        else None
    )
    if quality_gates:
        for key, threshold in quality_gates.items():
            if key in measured and measured[key] < float(threshold):
                raise HTTPException(
                    status_code=422,
                    detail="Held-out evaluation does not meet configured quality gates.",
                )

    await training_repository.lock_import_job(db, job)
    if job.status != TrainingStatus.WAITING_IMPORT.value:
        checksum = hashlib.sha256(content).hexdigest()
        if job.status == TrainingStatus.COMPLETED.value and job.model_version_id:
            existing = await registry_repository.get_version(db, job.model_version_id)
            if existing is not None and existing.checksum == checksum:
                return job
        raise HTTPException(status_code=409, detail="Training job changed during import.")

    dataset_version = await workspace_get(db, CrystalDatasetVersion, job.dataset_version_id)
    if dataset_version is None:
        raise HTTPException(status_code=404, detail="Training dataset snapshot is unavailable.")
    if (
        dataset_version.status != DatasetVersionStatus.PUBLISHED.value
        or dataset_version.checksum != dataset_checksum
    ):
        raise HTTPException(status_code=409, detail="Training dataset version changed.")
    try:
        validate_training_snapshot(dataset_version.manifest_json, job.dataset_checksum)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if dataset_version.manifest_json.get("task_type", "detection") != task:
        raise HTTPException(status_code=409, detail="Training task does not match the dataset.")
    inference_metadata = training_inference_metadata(
        job, metadata_json, manifest=dataset_version.manifest_json
    )
    target_model_id = model_id or job.model_id
    if target_model_id is not None:
        model = await registry_repository.get_model(db, target_model_id)
        if model is None:
            raise HTTPException(status_code=404, detail="Model not found.")
        if model.task_type != inference_metadata["task"]:
            raise HTTPException(
                status_code=422, detail="Target model task does not match the dataset."
            )
    else:
        model = await registry_service.create_model(
            db,
            user_id=user_id,
            name=model_name or f"{job.name}-external",
            task_type=inference_metadata["task"],
            description="Registered from a measured external training import.",
            license=None,
            commit=False,
        )

    provenance = {
        "job_id": job.id,
        "provider": "external",
        "dataset_version_checksum": dataset_checksum,
        "seed": job.seed,
        "dependency_versions": job.dependency_versions_json or {},
        "held_out_evaluation": measured,
    }
    try:
        ready = await registry_service.upload_model_version(
            db,
            user_id=user_id,
            model_id=model.id,
            version=version or f"import-{job.id[:8]}",
            model_format="onnx",
            filename=filename,
            content=content,
            metadata_json=inference_metadata,
            provenance_json=provenance,
            commit=False,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail="External model import is invalid.") from exc

    if isinstance(getattr(ready, "storage_key", None), str):
        staged_artifacts.append(ready.storage_key)
    validated = await registry_service.validate_model_version(
        db,
        user_id=user_id,
        version_id=ready.id,
        commit=False,
    )
    if validated.status != "ready":
        raise HTTPException(
            status_code=422,
            detail="External ONNX artifact failed model validation.",
        )

    completed = await db.execute(
        update(CrystalTrainingJob)
        .where(
            CrystalTrainingJob.id == job.id,
            CrystalTrainingJob.status == TrainingStatus.WAITING_IMPORT.value,
        )
        .values(
            model_id=model.id,
            model_version_id=validated.id,
            status=TrainingStatus.COMPLETED.value,
            metrics_json={"test": measured, "evaluation_origin": "external_unverified"},
            evaluation_json={
                **measured,
                "origin": "external_unverified",
                "artifact_checksum": hashlib.sha256(
                    json.dumps(
                        evaluation, sort_keys=True, separators=(",", ":"), allow_nan=False
                    ).encode()
                ).hexdigest(),
            },
            logs_json=[
                "External ONNX artifact validated successfully.",
                "External evaluation recorded as unverified; independent evaluation is required.",
            ],
            progress=1.0,
            completed_at=datetime.now(UTC),
            error_message=None,
        )
    )
    if cast(CursorResult[Any], completed).rowcount != 1:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Training job changed during import.")
    return job


async def complete_external_import(db: AsyncSession, **kwargs: Any) -> CrystalTrainingJob:
    staged_artifacts: list[str] = []
    try:
        job = await _complete_external_import(db, staged_artifacts=staged_artifacts, **kwargs)
    except (Exception, asyncio.CancelledError):
        await db.rollback()
        for storage_key in staged_artifacts:
            await registry_service.discard_uncommitted_artifact(storage_key)
        raise
    try:
        await db.commit()
    except (Exception, asyncio.CancelledError):
        # A lost commit response is ambiguous: deleting the blob could corrupt a committed row.
        # Keep it for reconciliation rather than deleting potentially registered model bytes.
        await db.rollback()
        raise
    await db.refresh(job)
    return job


import_external_job = complete_external_import
complete_external_training_import = complete_external_import


async def _published_training_dataset(
    db: AsyncSession, dataset_version_id: str, max_items: int
) -> CrystalDatasetVersion:
    dataset_version = await workspace_get(db, CrystalDatasetVersion, dataset_version_id)
    if dataset_version is None:
        raise HTTPException(status_code=404, detail="Dataset version not found.")
    if dataset_version.status != DatasetVersionStatus.PUBLISHED.value:
        raise HTTPException(
            status_code=409, detail="Training requires a published immutable dataset version."
        )
    if dataset_version.manifest_json.get("task_type", "detection") not in {
        "detection",
        "anomaly",
        "classification",
        "semantic_segmentation",
    }:
        raise HTTPException(
            status_code=409,
            detail=(
                "Training jobs support detection, anomaly, classification and binary "
                "semantic segmentation."
            ),
        )
    try:
        validate_training_snapshot(dataset_version.manifest_json, dataset_version.checksum)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if dataset_version.test_count == 0 or dataset_version.validation_count == 0:
        raise HTTPException(
            status_code=400, detail="Dataset version has no held-out validation/test data."
        )
    if len(dataset_version.manifest_json.get("items", [])) > max_items:
        raise HTTPException(
            status_code=400, detail="Dataset exceeds the configured training item limit."
        )
    return dataset_version


def _require_provider_ready(provider: str) -> None:
    if provider == "local":
        # The dedicated ai-batch worker is started on demand when the job is created.
        return
    capability = training_provider_capabilities()[provider]
    if not capability.enabled or not capability.ready:
        raise HTTPException(status_code=503, detail=capability.reason)


async def _validate_training_choices(
    db: AsyncSession, manifest: dict, config: dict, provider: str, model_id: str | None
) -> None:
    task = manifest.get("task_type", "detection")
    expected_task = _training_task(config["base_model"])
    if task != expected_task:
        raise HTTPException(
            status_code=422,
            detail=("Choose a base model that matches the dataset task."),
        )
    anomaly = expected_task == "anomaly"
    if provider in {"kaggle", "colab"} and config["device"] != "cpu":
        raise HTTPException(
            status_code=422,
            detail="Kaggle and Colab training packages use the locked CPU runtime.",
        )
    if expected_task in {"classification", "semantic_segmentation"} and (
        config["device"] != "cpu" or config["image_size"] > _MAX_SUPERVISED_IMAGE_SIZE
    ):
        raise HTTPException(
            status_code=422,
            detail="Classification and binary segmentation use CPU with image sizes up to 512.",
        )
    if expected_task in {"classification", "semantic_segmentation"}:
        _validate_supervised_snapshot_choices(manifest, expected_task)
    if anomaly and (
        config["device"] != "cpu"
        or config["image_size"] > _MAX_ANOMALY_IMAGE_SIZE
        or config["learning_rate"] != _ANOMALY_LEARNING_RATE
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Anomaly training uses CPU, full batches, learning rate 0.001 "
                "and image sizes up to 1024; use 64 for MVTec."
            ),
        )
    gates = config.get("quality_gates") or {}
    required_metrics = {
        "anomaly": {"precision", "recall", "f1", "accuracy"},
        "classification": {"accuracy", "macro_f1"},
        "semantic_segmentation": {"precision", "recall", "f1", "iou"},
    }.get(expected_task, {"map50", "map50_95", "precision", "recall"})
    if set(gates) - required_metrics:
        raise HTTPException(status_code=422, detail="Quality gates do not match the dataset task.")
    if model_id:
        target = await registry_repository.get_model(db, model_id)
        expected_task = _inference_task(task)
        if target is None:
            raise HTTPException(status_code=404, detail="Target model not found.")
        if target.task_type != expected_task:
            raise HTTPException(
                status_code=422, detail="Target model task does not match the dataset."
            )


async def create_job(  # noqa: PLR0913, C901
    db: AsyncSession,
    *,
    user_id: str,
    dataset_version_id: str,
    model_id: str | None,
    name: str,
    provider: str,
    config: dict[str, Any],
    idempotency_key: str | None = None,
    seed: int = 42,
    timeout_seconds: int = 1800,
    max_items: int = 10000,
) -> CrystalTrainingJob:
    await authorize_crystal_operator(db, user_id, editor=True)
    if provider not in {"local", "external", "kaggle", "colab"}:
        raise HTTPException(status_code=422, detail="Unsupported training provider.")
    _require_provider_ready(provider)
    if not idempotency_key:
        raise HTTPException(
            status_code=400, detail="Idempotency-Key is required for training submission."
        )
    try:
        TrainingExecutionLimits.model_validate(
            {"timeout_seconds": timeout_seconds, "max_items": max_items}
        )
        normalized_config = normalize_training_config(
            config,
            epochs=int(config.get("epochs", 50))
            if "epochs" not in config
            else int(config["epochs"]),
            batch_size=int(config.get("batch_size", 16)),
            image_size=int(config.get("image_size", 640)),
            learning_rate=float(config.get("learning_rate", 0.001)),
            seed=seed,
            base_model=config.get("base_model", "yolo11n.pt"),
            device=config.get("device", "cpu"),
            quality_gates=config.get("quality_gates"),
            allow_validated_controlled=True,
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    dataset_version = await _published_training_dataset(db, dataset_version_id, max_items)
    await _validate_training_choices(
        db, dataset_version.manifest_json, normalized_config, provider, model_id
    )

    payload = {
        "dataset_version_id": dataset_version_id,
        "model_id": model_id,
        "name": name,
        "provider": provider,
        "config": config,
        "seed": seed,
        "timeout_seconds": timeout_seconds,
        "max_items": max_items,
    }
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()

    existing = await db.scalar(
        workspace_select(CrystalTrainingJob)
        .where(CrystalTrainingJob.created_by_id == user_id)
        .where(CrystalTrainingJob.idempotency_key == idempotency_key)
    )
    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise HTTPException(
                status_code=409, detail="Idempotency key reused for a different training request."
            )
        return existing

    entity = CrystalTrainingJob(
        dataset_version_id=dataset_version_id,
        model_id=model_id,
        name=name,
        provider=provider,
        status=(
            TrainingStatus.WAITING_IMPORT.value
            if provider in {"external", "kaggle", "colab"}
            else TrainingStatus.QUEUED.value
        ),
        config_json=normalized_config,
        total_epochs=int(normalized_config.get("epochs", 50)),
        seed=seed,
        timeout_seconds=timeout_seconds,
        max_items=max_items,
        dataset_checksum=dataset_version.checksum,
        dataset_snapshot_json=dataset_version.manifest_json,
        dependency_versions_json={"python": "runtime-version-not-recorded"},
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
        created_by_id=user_id,
    )
    db.add(entity)
    await db.flush()

    if provider == "local":
        event = CrystalTrainingOutbox(
            job_id=entity.id,
            payload_json={"job_id": entity.id, "version": 1, "attempt": 1},
        )
        db.add(event)
    else:
        try:
            remote_provider = get_training_provider(provider)
            remote_result = await asyncio.to_thread(
                remote_provider.execute,
                job_id=entity.id,
                dataset_version=dataset_version,
                config=normalized_config,
                max_items=max_items,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Unable to generate the remote training package.",
            ) from exc
        entity.metrics_json = remote_result.metrics
        entity.logs_json = remote_result.logs
        entity.portable_export_json = remote_result.portable_export
        entity.export_checksum = remote_result.export_checksum
        entity.export_storage_key = remote_result.export_storage_key

    await AuditRepository(db).log(
        "crystal.training_job.created",
        user_id=user_id,
        resource_type="crystal_training_job",
        resource_id=entity.id,
        metadata={"dataset_version_id": dataset_version_id, "provider": provider},
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await db.scalar(
            workspace_select(CrystalTrainingJob)
            .where(CrystalTrainingJob.created_by_id == user_id)
            .where(CrystalTrainingJob.idempotency_key == idempotency_key)
        )
        if existing is not None and existing.request_fingerprint == fingerprint:
            return existing
        raise HTTPException(status_code=409, detail="Training submission conflict.") from None
    await db.refresh(entity)
    logger.info(
        "Training job created provider=%s status=%s",
        provider,
        entity.status,
        extra={
            "event": "training_job_created",
            "job_id": entity.id,
            "provider": provider,
            "status": entity.status,
        },
    )
    if provider == "local":
        await _start_dedicated_training_worker(entity.id)
    return entity


async def _start_dedicated_training_worker(job_id: str) -> None:
    """Start the on-demand ai-batch worker and dispatch queued training immediately.

    The dev worker supervisor spawns a dedicated worker process; the outbox
    dispatcher publishes pending training events to its queue without waiting
    for the beat scheduler.
    """
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.workers.dev_worker_supervisor import signal_worker_start  # noqa: PLC0415
    from backend.workers.tasks import run_crystal_training_task  # noqa: PLC0415

    logger.info(
        "Signaling dedicated training worker job_id=%s",
        job_id,
        extra={"event": "training_worker_start_signaled", "job_id": job_id},
    )
    try:
        await signal_worker_start("ai-batch")
    except Exception:
        logger.warning(
            "Unable to signal the ai-batch worker start; the queued job stays pending.",
            extra={"event": "training_worker_start_failed", "job_id": job_id},
        )
    try:
        async with SessionLocal() as dispatch_db:
            published = await dispatch_training_outbox(
                dispatch_db,
                publisher=lambda **kwargs: run_crystal_training_task.apply_async(  # type: ignore[attr-defined]
                    kwargs=kwargs,
                    task_id=kwargs["event_id"],
                ),
            )
        logger.info(
            "Training outbox dispatched events=%d job_id=%s",
            published,
            job_id,
            extra={"event": "training_outbox_dispatched", "job_id": job_id},
        )
    except Exception:
        logger.warning(
            "Unable to dispatch the training outbox; the job stays queued for the scheduler.",
            extra={"event": "training_outbox_dispatch_failed", "job_id": job_id},
        )


async def cancel_job(db: AsyncSession, *, user_id: str, job_id: str) -> CrystalTrainingJob:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_job(db, user_id=user_id, job_id=job_id)
    cancelled = await training_repository.cancel_job(db, job_id=job_id)
    if cancelled is None:
        raise HTTPException(status_code=409, detail="Training job is already terminal.")
    entity = cancelled
    await AuditRepository(db).log(
        "crystal.training_job.cancelled",
        user_id=user_id,
        resource_type="crystal_training_job",
        resource_id=job_id,
    )
    await db.commit()
    await db.refresh(entity)
    logger.info(
        "Training job cancelled job_id=%s",
        job_id,
        extra={"event": "training_job_cancelled", "job_id": job_id},
    )
    return entity


async def delete_job(db: AsyncSession, *, user_id: str, job_id: str) -> None:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_job(db, user_id=user_id, job_id=job_id)
    if entity.status in {TrainingStatus.QUEUED.value, TrainingStatus.RUNNING.value}:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a job that is queued or running. Cancel it first.",
        )
    await training_repository.delete_job(db, entity)
    await AuditRepository(db).log(
        "crystal.training_job.deleted",
        user_id=user_id,
        resource_type="crystal_training_job",
        resource_id=job_id,
    )
    await db.commit()
    logger.info(
        "Training job deleted job_id=%s",
        job_id,
        extra={"event": "training_job_deleted", "job_id": job_id},
    )


async def _attempt_active(db: AsyncSession, attempt: training_repository.TrainingAttempt) -> bool:
    return await training_repository.is_attempt_active(
        db,
        job_id=attempt.job_id,
        lease_owner=attempt.lease_owner,
        attempt_count=attempt.attempt_count,
    )


class _StaleTrainingAttempt(RuntimeError):
    """The claimed generation is no longer authoritative."""


async def _register_trained_model(
    db: AsyncSession,
    claimed: CrystalTrainingJob,
    dataset_version: CrystalDatasetVersion,
    result: Any,
    test_metrics: dict,
    attempt: training_repository.TrainingAttempt,
) -> tuple[str, str]:
    """Register a model without committing beyond the attempt fence."""
    if not await _attempt_active(db, attempt):
        raise _StaleTrainingAttempt
    inference_metadata = training_inference_metadata(
        claimed, result.portable_export.get("metadata"), manifest=dataset_version.manifest_json
    )
    model = await registry_repository.get_model(db, claimed.model_id) if claimed.model_id else None
    if model is None:
        model = await registry_repository.create_model(
            db,
            name=f"{claimed.name}-trained",
            task_type=inference_metadata["task"],
            description="Registered from a measured held-out training evaluation.",
            created_by_id=claimed.created_by_id,
        )
    if not await _attempt_active(db, attempt):
        raise _StaleTrainingAttempt
    version = await registry_repository.create_version(
        db,
        model_id=model.id,
        version=f"train-{claimed.id[:8]}-a{attempt.attempt_count}",
        model_format="onnx",
        storage_key=result.export_storage_key,
        checksum=result.export_checksum,
        metadata_json=inference_metadata,
        provenance_json=parse_training_provenance(
            {
                "job_id": claimed.id,
                "provider": claimed.provider,
                "dataset_version_checksum": dataset_version.checksum,
                "seed": claimed.seed,
                "dependency_versions": result.portable_export.get("dependencies", {}),
                "held_out_evaluation": test_metrics,
            }
        ),
        created_by_id=claimed.created_by_id,
    )
    ready = await registry_service.validate_model_version(
        db, user_id=claimed.created_by_id, version_id=version.id, commit=False
    )
    if ready.status != "ready":
        raise RuntimeError("Registered ONNX artifact failed validation.")
    if not await _attempt_active(db, attempt):
        raise _StaleTrainingAttempt
    return model.id, ready.id


async def _complete_local_training(
    db: AsyncSession,
    claimed: CrystalTrainingJob,
    dataset_version: CrystalDatasetVersion,
    result: Any,
    attempt: training_repository.TrainingAttempt,
) -> None:
    if not await _attempt_active(db, attempt):
        # This is a no-op for a replacement generation. If cancellation was
        # requested on the same generation, it performs the terminal write.
        await training_repository.finalize_cancelled(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
        )
        return

    test_metrics = result.metrics.get("test", {})
    evaluation_schema = {
        "anomaly": AnomalyEvaluation,
        "classification": ClassificationEvaluation,
        "semantic_segmentation": SegmentationEvaluation,
    }.get(dataset_version.manifest_json.get("task_type"), HeldOutEvaluation)
    try:
        test_metrics = evaluation_schema.model_validate(test_metrics).model_dump()
    except ValueError as exc:
        raise RuntimeError("Held-out test metrics are invalid for this task.") from exc
    quality_gates = claimed.config_json.get("quality_gates")
    if quality_gates:
        for key, threshold in quality_gates.items():
            if key in test_metrics and test_metrics[key] < float(threshold):
                raise RuntimeError("Held-out test metrics did not meet configured quality gates.")

    try:
        model_id, version_id = await _register_trained_model(
            db, claimed, dataset_version, result, test_metrics, attempt
        )
        finalized = await training_repository.finalize_success(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
            model_id=model_id,
            model_version_id=version_id,
            metrics=result.metrics,
            logs=result.logs,
            portable_export=result.portable_export,
            export_storage_key=result.export_storage_key,
            export_checksum=result.export_checksum,
            evaluation=test_metrics,
            dependencies=result.portable_export.get("dependencies", {}),
            commit=False,
        )
        if not finalized:
            # Registry writes and the job completion share this transaction.
            # A stale generation must roll both sides back.
            await db.rollback()
            return
        await db.commit()
    except Exception:
        await db.rollback()
        raise


async def _execute_claimed_training(
    db: AsyncSession,
    claimed: CrystalTrainingJob,
    dataset_version: CrystalDatasetVersion,
    attempt: training_repository.TrainingAttempt,
) -> None:
    ValidatedTrainingConfig.model_validate(claimed.config_json)
    TrainingExecutionLimits.model_validate(
        {"timeout_seconds": claimed.timeout_seconds, "max_items": claimed.max_items}
    )
    if claimed.config_json["seed"] != claimed.seed:
        raise ValueError("Stored training seed does not match the job.")
    provider = get_training_provider(claimed.provider)
    logger.info(
        "Training execution started provider=%s base_model=%s device=%s",
        claimed.provider,
        claimed.config_json.get("base_model"),
        claimed.config_json.get("device"),
        extra={
            "event": "training_execution_started",
            "job_id": claimed.id,
            "provider": claimed.provider,
            "attempt": attempt.attempt_count,
        },
    )
    if claimed.provider == "external":
        result = await asyncio.to_thread(
            provider.execute,
            job_id=claimed.id,
            dataset_version=dataset_version,
            config=claimed.config_json,
            max_items=claimed.max_items,
        )
        await training_repository.finalize_waiting_import(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
            metrics=result.metrics,
            logs=result.logs,
            portable_export=result.portable_export,
            export_storage_key=result.export_storage_key,
            export_checksum=result.export_checksum,
        )
        return

    loop = asyncio.get_running_loop()

    async def fresh_cancel_check() -> bool:
        if not await _attempt_active(db, attempt):
            return True
        # False means the lease was lost or expired; the provider must stop,
        # rather than continuing as an unfenced zombie worker.
        return not await training_repository.heartbeat_job(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
        )

    def cancellation_check() -> bool:
        future = asyncio.run_coroutine_threadsafe(fresh_cancel_check(), loop)
        return future.result(timeout=5)

    result = await asyncio.to_thread(
        provider.execute,
        job_id=claimed.id,
        dataset_version=dataset_version,
        config=claimed.config_json,
        cancel_check=cancellation_check,
        timeout_seconds=claimed.timeout_seconds,
        max_items=claimed.max_items,
        attempt_count=attempt.attempt_count,
    )
    await _complete_local_training(db, claimed, dataset_version, result, attempt)


async def _current_training_job(db: AsyncSession, job_id: str) -> CrystalTrainingJob | None:
    await db.commit()
    return await workspace_get(db, CrystalTrainingJob, job_id)


async def execute_job(
    db: AsyncSession, *, job_id: str, expected_attempt: int | None = None
) -> CrystalTrainingJob | None:
    """Claim and execute one durable generation; duplicate deliveries are fenced."""
    worker_id = f"celery-{uuid4()}"
    claimed = await claim_job(
        db,
        job_id=job_id,
        worker_id=worker_id,
        expected_attempt=expected_attempt,
    )
    if claimed is None:
        return None
    # Capture identity before any subsequent query, heartbeat, or commit can
    # refresh the ORM identity map.
    attempt = training_repository.TrainingAttempt.from_job(claimed)
    logger.info(
        "Training job claimed provider=%s attempt=%d",
        claimed.provider,
        attempt.attempt_count,
        extra={
            "event": "training_job_claimed",
            "job_id": attempt.job_id,
            "provider": claimed.provider,
            "attempt": attempt.attempt_count,
        },
    )
    started = perf_counter()

    dataset_version = await workspace_get(db, CrystalDatasetVersion, claimed.dataset_version_id)
    if dataset_version is None or dataset_version.status != DatasetVersionStatus.PUBLISHED.value:
        await training_repository.finalize_failure(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
            error_message="Published dataset snapshot is unavailable.",
        )
        return await _current_training_job(db, job_id)
    try:
        validate_training_snapshot(dataset_version.manifest_json, claimed.dataset_checksum or "")
    except ValueError as exc:
        await training_repository.finalize_failure(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
            error_message=str(exc),
        )
        return await _current_training_job(db, job_id)

    try:
        await _execute_claimed_training(db, claimed, dataset_version, attempt)
    except TimeoutError as exc:
        outcome = await training_repository.finalize_failure(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
            error_message="Training timed out.",
        )
        logger.warning(
            "Training job timed out job_id=%s attempt=%d outcome=%s",
            attempt.job_id,
            attempt.attempt_count,
            outcome,
            extra={
                "event": "training_job_failed",
                "job_id": attempt.job_id,
                "attempt": attempt.attempt_count,
                "outcome": outcome,
                "error_type": type(exc).__name__,
                "duration_ms": round((perf_counter() - started) * 1000, 1),
            },
        )
    except Exception as exc:
        outcome = await training_repository.finalize_failure(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
            error_message=f"Training failed: {exc}"[:500],
        )
        logger.exception(
            "Training job execution failed job_id=%s attempt=%d outcome=%s error=%s",
            attempt.job_id,
            attempt.attempt_count,
            outcome,
            exc,
            extra={
                "event": "training_job_failed",
                "job_id": attempt.job_id,
                "attempt": attempt.attempt_count,
                "outcome": outcome,
                "error_type": type(exc).__name__,
                "duration_ms": round((perf_counter() - started) * 1000, 1),
            },
        )
    else:
        logger.info(
            "Training job completed job_id=%s",
            attempt.job_id,
            extra={
                "event": "training_job_completed",
                "job_id": attempt.job_id,
                "provider": claimed.provider,
                "attempt": attempt.attempt_count,
                "outcome": "success",
                "duration_ms": round((perf_counter() - started) * 1000, 1),
            },
        )
    return await _current_training_job(db, job_id)


async def claim_job(
    db: AsyncSession,
    *,
    job_id: str,
    worker_id: str,
    expected_attempt: int | None = None,
) -> CrystalTrainingJob | None:
    """Atomically claim a queued generation and return a detached snapshot."""
    return await training_repository.claim_job(
        db,
        job_id=job_id,
        worker_id=worker_id,
        expected_attempt=expected_attempt,
    )


async def recover_stale_jobs(
    db: AsyncSession, *, now: datetime | None = None, limit: int = 100
) -> int:
    """Requeue or terminate expired attempts and create durable dispatches."""
    return await training_repository.recover_stale_jobs(db, now=now, limit=limit)


async def dispatch_training_outbox(db: AsyncSession, *, publisher: Any, limit: int = 100) -> int:
    """Publish claimed events outside DB locks and fence every acknowledgement."""
    rows = await training_repository.claim_outbox_rows(db, limit=limit, lease_owner=str(uuid4()))
    published = 0
    for event in rows:
        lease_owner = event.lease_owner
        if lease_owner is None:
            raise RuntimeError("Outbox row has no lease owner.")
        kwargs = {"job_id": event.job_id, "event_id": event.event_id}
        attempt = event.payload_json.get("attempt")
        if attempt is not None:
            kwargs["attempt"] = attempt
        try:
            result = await asyncio.to_thread(publisher, **kwargs)
            if isawaitable(result):
                await result
        except Exception:
            await training_repository.mark_outbox_failure(
                db, event_id=event.event_id, lease_owner=lease_owner
            )
            continue
        if await training_repository.mark_outbox_published(
            db, event_id=event.event_id, lease_owner=lease_owner
        ):
            published += 1
    return published
