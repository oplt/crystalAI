import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime
from inspect import isawaitable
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
    AnomalyEvaluation,
    HeldOutEvaluation,
    TrainingExecutionLimits,
    ValidatedTrainingConfig,
    normalize_training_config,
)

_MAX_ANOMALY_IMAGE_SIZE = 1024
_ANOMALY_LEARNING_RATE = 0.001


def training_inference_metadata(
    job: Any, metadata: dict | None, *, manifest: dict | None = None
) -> dict:
    manifest = manifest if manifest is not None else job.dataset_snapshot_json
    size = job.config_json.get("image_size", 640)
    if manifest.get("task_type", "detection") != "anomaly":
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
    if job.provider != "external":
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

    task = "anomaly" if validated_config.base_model in ANOMALY_BASE_MODELS else "detection"
    try:
        measured = (
            (AnomalyEvaluation if task == "anomaly" else HeldOutEvaluation)
            .model_validate(evaluation)
            .model_dump()
        )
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
    if dataset_version.manifest_json.get("task_type", "detection") not in {"detection", "anomaly"}:
        raise HTTPException(
            status_code=409,
            detail=("Training jobs support detection and anomaly datasets."),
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
    capability = training_provider_capabilities()[provider]
    if not capability.enabled or not capability.ready:
        raise HTTPException(status_code=503, detail=capability.reason)


async def _validate_training_choices(
    db: AsyncSession, manifest: dict, config: dict, provider: str, model_id: str | None
) -> None:
    task = manifest.get("task_type", "detection")
    anomaly = config["base_model"] in ANOMALY_BASE_MODELS
    if (task == "anomaly") != anomaly:
        raise HTTPException(
            status_code=422,
            detail=(
                "Choose an anomaly model for anomaly datasets "
                "and a YOLO checkpoint for detection datasets."
            ),
        )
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
    required_metrics = (
        {"precision", "recall", "f1", "accuracy"}
        if anomaly
        else {"map50", "map50_95", "precision", "recall"}
    )
    if set(gates) - required_metrics:
        raise HTTPException(status_code=422, detail="Quality gates do not match the dataset task.")
    if provider == "local":
        from backend.modules.crystal.training.readiness import ready_training_workers  # noqa: PLC0415

        if not any(
            config["base_model"] in w["base_models"] and config["device"] in w["devices"]
            for w in ready_training_workers()
        ):
            raise HTTPException(
                status_code=503, detail="No ready worker has the requested base model and device."
            )
    if model_id:
        target = await registry_repository.get_model(db, model_id)
        expected_task = "anomaly" if anomaly else "object_detection"
        if target is None:
            raise HTTPException(status_code=404, detail="Target model not found.")
        if target.task_type != expected_task:
            raise HTTPException(
                status_code=422, detail="Target model task does not match the dataset."
            )


async def create_job(  # noqa: PLR0913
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
    if provider not in {"local", "external"}:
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
            if provider == "external"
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
            external_provider = get_training_provider("external")
            external_result = await asyncio.to_thread(
                external_provider.execute,
                job_id=entity.id,
                dataset_version=dataset_version,
                config=normalized_config,
                max_items=max_items,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Unable to generate the external training package.",
            ) from exc
        entity.metrics_json = external_result.metrics
        entity.logs_json = external_result.logs
        entity.portable_export_json = external_result.portable_export
        entity.export_checksum = external_result.export_checksum
        entity.export_storage_key = external_result.export_storage_key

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
    return entity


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
    return entity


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
    evaluation_schema = (
        AnomalyEvaluation
        if dataset_version.manifest_json.get("task_type") == "anomaly"
        else HeldOutEvaluation
    )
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
    except TimeoutError:
        await training_repository.finalize_failure(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
            error_message="Training timed out.",
        )
    except Exception:
        await training_repository.finalize_failure(
            db,
            job_id=attempt.job_id,
            lease_owner=attempt.lease_owner,
            attempt_count=attempt.attempt_count,
            error_message="Training failed. See the training job logs.",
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
