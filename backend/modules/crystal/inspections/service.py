"""Application services for Crystal inspection creation and execution."""

import asyncio
import base64
import binascii
import contextlib
import hashlib
import json
import logging
import math
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.storage import ObjectStorage, ObjectTooLargeError
from backend.modules.crystal.inspections import repository
from backend.modules.crystal.inspections import runtime as runtime_contracts
from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    CrystalInspectionResult,
    ExecutionStatus,
    InspectionDecision,
)
from backend.modules.crystal.inspections.schemas import (
    InspectionRuleSchema,
    RuntimeInferenceResponse,
    validate_rule_configuration,
)
from backend.modules.crystal.inspections.stages import build_stage_execution
from backend.modules.crystal.model_registry import repository as registry_repository
from backend.modules.crystal.model_registry.models import ModelVersionStatus
from backend.modules.crystal.model_registry.schemas import parse_model_inference_metadata
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.relations import validate_inspection_links
from backend.modules.crystal.repository import workspace_select

logger = logging.getLogger(__name__)

# Kept as a module-level alias for legacy callers that patch this function.
get_version = registry_repository.get_version

_ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
_CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".bmp": "image/bmp",
    ".webp": "image/webp",
}
_LOCAL_IMAGE_FALLBACK_DIR = Path(settings.STORAGE_LOCAL_ROOT) / "crystal-inspection-images"
_LOCAL_MODEL_FALLBACK_DIR = Path(settings.STORAGE_LOCAL_ROOT) / "crystal-model-artifacts"
_PRIVATE_CACHE_CONTROL = "private, max-age=3600"
_WEBP_HEADER_SIZE = 12
_MAX_IDEMPOTENCY_KEY_LENGTH = 128
_EVIDENCE_STREAM_CHUNK_BYTES = 64 * 1024
_MAX_FILENAME_LENGTH = 255


@dataclass(frozen=True)
class ImageValidationResult:
    extension: str
    size_bytes: int
    checksum: str
    content_type: str


@dataclass
class InspectionExecutionOutcome:
    retry_delay_seconds: float | None = None
    inspection: Any = None
    result: Any = None


def _value(entity: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        value = getattr(entity, name, None)
        if value is not None:
            return value
    return default


def _validate_storage_key(storage_key: str) -> None:
    if (
        not storage_key
        or storage_key.startswith("/")
        or "\\" in storage_key
        or "\x00" in storage_key
        or any(part in {"", ".", ".."} for part in storage_key.split("/"))
    ):
        raise ValueError("Invalid storage key.")


def _local_path(storage_key: str) -> Path:
    _validate_storage_key(storage_key)
    root = (
        _LOCAL_MODEL_FALLBACK_DIR
        if storage_key.startswith("crystal/models/")
        else _LOCAL_IMAGE_FALLBACK_DIR
    )
    target = (root / storage_key).resolve()
    if root.resolve() not in target.parents:
        raise ValueError("Invalid storage key.")
    return target


async def _storage_put(
    storage: Any, storage_key: str, content: bytes, *, content_type: str
) -> None:
    _validate_storage_key(storage_key)
    putter = getattr(storage, "put_bytes", None)
    if putter is not None:
        await putter(storage_key, content, content_type=content_type)
        return
    if storage.is_configured:
        await storage.upload_bytes(
            object_key=storage_key,
            body=content,
            content_type=content_type,
            cache_control=_PRIVATE_CACHE_CONTROL,
        )
        return
    target = _local_path(storage_key)

    def write() -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    await asyncio.to_thread(write)


async def _storage_get(storage: Any, storage_key: str) -> bytes:
    _validate_storage_key(storage_key)
    getter = getattr(storage, "get_bytes", None)
    if getter is not None:
        return await getter(storage_key)
    if storage.is_configured:
        return await storage.download_bytes(storage_key)
    target = _local_path(storage_key)
    if not await asyncio.to_thread(target.exists):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inspection evidence or model artifact not found in storage.",
        )
    return await asyncio.to_thread(target.read_bytes)


def _evidence_too_large() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail="Inspection evidence exceeds the maximum allowed size.",
    )


async def _stream_local_file(
    target: Path, *, max_bytes: int, chunk_size: int
) -> tuple[int, AsyncIterator[bytes]]:
    if not await asyncio.to_thread(target.exists):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inspection evidence or model artifact not found in storage.",
        )
    file_size = (await asyncio.to_thread(target.stat)).st_size
    if file_size > max_bytes:
        raise _evidence_too_large()

    async def _iter_local() -> AsyncIterator[bytes]:
        handle = await asyncio.to_thread(target.open, "rb")
        total = 0
        try:
            while chunk := await asyncio.to_thread(handle.read, chunk_size):
                total += len(chunk)
                if total > max_bytes:
                    raise _evidence_too_large()
                yield chunk
        finally:
            await asyncio.to_thread(handle.close)

    return file_size, _iter_local()


async def _storage_stream(
    storage: Any,
    storage_key: str,
    *,
    max_bytes: int,
    chunk_size: int = _EVIDENCE_STREAM_CHUNK_BYTES,
) -> tuple[int | None, AsyncIterator[bytes]]:
    _validate_storage_key(storage_key)
    getter = getattr(storage, "get_bytes", None)
    if getter is not None:
        data = await getter(storage_key)
        if len(data) > max_bytes:
            raise _evidence_too_large()

        async def _iter_bytes() -> AsyncIterator[bytes]:
            for offset in range(0, len(data), chunk_size):
                yield data[offset : offset + chunk_size]

        return len(data), _iter_bytes()

    if storage.is_configured:
        try:
            return await storage.get_object_size_and_stream(
                storage_key,
                chunk_size=chunk_size,
                max_bytes=max_bytes,
            )
        except ObjectTooLargeError as exc:
            raise _evidence_too_large() from exc

    return await _stream_local_file(
        _local_path(storage_key), max_bytes=max_bytes, chunk_size=chunk_size
    )


def _normalize_idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if len(normalized) > _MAX_IDEMPOTENCY_KEY_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Idempotency key exceeds the {_MAX_IDEMPOTENCY_KEY_LENGTH}-character limit.",
        )
    return normalized


async def _storage_delete(storage: Any, storage_key: str) -> None:
    """Best-effort cleanup for an upload whose database insert did not commit."""
    _validate_storage_key(storage_key)
    deleter = getattr(storage, "delete_object_or_raise", None) or getattr(
        storage, "delete_object", None
    )
    if deleter is not None:
        await deleter(storage_key)
        return
    if getattr(storage, "is_configured", False):
        delete_or_raise = getattr(storage, "delete_object_or_raise", None)
        if delete_or_raise is not None:
            await delete_or_raise(storage_key)
        return
    target = _local_path(storage_key)
    with contextlib.suppress(FileNotFoundError):
        target.unlink()


async def _publish_inspection(inspection_id: str) -> None:
    """Publish one inspection after its dispatch outbox row is committed."""
    from backend.workers.crystal.batch_inference import queue_inspection  # noqa: PLC0415

    await queue_inspection(inspection_id=inspection_id)


async def _discard_uploaded_image(storage: Any, storage_key: str | None) -> None:
    if storage_key is None:
        return
    try:
        await _storage_delete(storage, storage_key)
    except Exception:
        logger.exception("Uncommitted inspection evidence cleanup failed")


def _signature_matches(extension: str, content: bytes) -> bool:
    if extension == ".png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in {".jpg", ".jpeg"}:
        return content.startswith(b"\xff\xd8\xff")
    if extension == ".bmp":
        return content.startswith(b"BM")
    if extension == ".webp":
        return (
            len(content) >= _WEBP_HEADER_SIZE
            and content[:4] == b"RIFF"
            and content[8:_WEBP_HEADER_SIZE] == b"WEBP"
        )
    return False


def validate_image_upload(
    content: bytes, content_type: str, filename: str
) -> ImageValidationResult:
    """Validate image extension, declared type, signature, size, and checksum."""
    if len(filename) > _MAX_FILENAME_LENGTH:
        raise ValueError(f"filename exceeds the {_MAX_FILENAME_LENGTH}-character limit.")
    extension = Path(filename).suffix.lower()
    if extension not in _ALLOWED_IMAGE_EXTS:
        raise ValueError(f"Unsupported image extension '{extension or 'none'}'.")
    if not content:
        raise ValueError("Uploaded image is empty.")
    max_bytes = getattr(settings, "STORAGE_MAX_OBJECT_BYTES", 100 * 1024 * 1024)
    if len(content) > max_bytes:
        raise ValueError("Uploaded image exceeds the maximum allowed size.")

    expected_type = _CONTENT_TYPES[extension]
    normalized_type = (content_type or "").split(";", 1)[0].strip().lower()
    if normalized_type in {"", "application/octet-stream"}:
        normalized_type = expected_type
    if normalized_type == "image/jpg":
        normalized_type = "image/jpeg"
    if normalized_type != expected_type:
        raise ValueError("Image content type does not match the file extension.")
    if not _signature_matches(extension, content):
        raise ValueError("Uploaded content is not a valid image for its extension.")

    return ImageValidationResult(
        extension=extension,
        size_bytes=len(content),
        checksum=hashlib.sha256(content).hexdigest(),
        content_type=expected_type,
    )


async def store_runtime_evidence(storage: Any, content: bytes) -> str:
    """Store immutable camera evidence in the inspection storage namespace."""
    key = f"crystal/inspections/{uuid4()}.jpg"
    try:
        await _storage_put(storage, key, content, content_type="image/jpeg")
    except Exception:
        with contextlib.suppress(Exception):
            await _storage_delete(storage, key)
        raise
    return key


async def discard_runtime_evidence(storage: Any, key: str) -> None:
    with contextlib.suppress(Exception):
        await _storage_delete(storage, key)


def _rule_dict(rule: InspectionRuleSchema | dict[str, Any]) -> dict[str, Any]:
    if isinstance(rule, InspectionRuleSchema):
        return rule.model_dump(mode="json")
    return dict(rule)


def _validated_rule_dicts(
    rules: Sequence[InspectionRuleSchema | dict[str, Any]],
) -> list[dict[str, Any]]:
    try:
        values = [_rule_dict(rule) for rule in rules]
        for value in values:
            InspectionRuleSchema.model_validate(value)
        validate_rule_configuration(values)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid inspection rules: {exc}",
        ) from exc
    return values


def _request_fingerprint(  # noqa: PLR0913 - explicit immutable request identity
    *,
    user_id: str,
    model_version_id: str,
    filename: str,
    image_checksum: str,
    content_type: str,
    rules_json: list[dict[str, Any]],
    station_id: str | None,
    recipe_version_id: str | None,
    deployment_id: str | None,
    product_id: str | None,
    batch_id: str | None,
    industrial_sequence_id: str | None,
) -> str:
    payload = {
        "user_id": user_id,
        "model_version_id": model_version_id,
        "filename": filename,
        "image_checksum": image_checksum,
        "content_type": content_type,
        "rules": rules_json,
        "station_id": station_id,
        "recipe_version_id": recipe_version_id,
        "deployment_id": deployment_id,
        "product_id": product_id,
        "batch_id": batch_id,
        "industrial_sequence_id": industrial_sequence_id,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _assert_same_request(existing: CrystalInspection, expected_fingerprint: str) -> None:
    stored_fingerprint = existing.request_fingerprint or _request_fingerprint(
        user_id=existing.created_by_id,
        model_version_id=existing.model_version_id,
        filename=existing.original_filename,
        image_checksum=existing.image_checksum,
        content_type=existing.image_content_type,
        rules_json=existing.rules_json,
        station_id=existing.station_id,
        recipe_version_id=existing.recipe_version_id,
        deployment_id=existing.deployment_id,
        product_id=existing.product_id,
        batch_id=existing.batch_id,
        industrial_sequence_id=existing.industrial_sequence_id,
    )
    if stored_fingerprint != expected_fingerprint:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inspection idempotency key conflicts with an existing request.",
        )


def _validated_submission(  # noqa: PLR0913 - mirrors the inspection request fields
    *,
    user_id: str,
    model_version_id: str,
    filename: str,
    content: bytes,
    content_type: str,
    rules: Sequence[InspectionRuleSchema | dict[str, Any]],
    station_id: str | None,
    recipe_version_id: str | None,
    deployment_id: str | None,
    product_id: str | None,
    batch_id: str | None,
    industrial_sequence_id: str | None,
) -> tuple[ImageValidationResult, list[dict[str, Any]], str]:
    try:
        validated = validate_image_upload(content, content_type, filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    rules_json = _validated_rule_dicts(rules)
    fingerprint = _request_fingerprint(
        user_id=user_id,
        model_version_id=model_version_id,
        filename=filename,
        image_checksum=validated.checksum,
        content_type=validated.content_type,
        rules_json=rules_json,
        station_id=station_id,
        recipe_version_id=recipe_version_id,
        deployment_id=deployment_id,
        product_id=product_id,
        batch_id=batch_id,
        industrial_sequence_id=industrial_sequence_id,
    )
    return validated, rules_json, fingerprint


def _validated_runtime_metadata(value: Any, runtime_client: Any) -> dict[str, Any]:
    allow_mock = settings.CRYSTAL_ALLOW_MOCK_INFERENCE or not isinstance(
        runtime_client,
        (runtime_contracts.SubprocessRuntimeClient, runtime_contracts.PersistentRuntimeClient),
    )
    try:
        return parse_model_inference_metadata(value, allow_mock=allow_mock)
    except ValueError as exc:
        is_mock = isinstance(value, dict) and value.get("provider") == "mock"
        code = (
            "MOCK_INFERENCE_DISABLED" if is_mock and not allow_mock else "INVALID_RUNTIME_METADATA"
        )
        raise runtime_contracts.RuntimeContractError(code, str(exc)) from exc


def _detection_dicts(response: RuntimeInferenceResponse) -> list[dict[str, Any]]:
    return [
        item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
        for item in response.detections
    ]


_METRIC_LATENCY_CEILING_MS = 300_000.0


def _metric_latency_ms(value: Any) -> float | None:
    """Return a finite metric sample, rejecting implausible runtime values.

    This is a metric sanity bound, not a station latency SLO. Invalid samples are
    omitted while outcome counters are still exported by the caller.
    """
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric) or not 0.0 <= numeric <= _METRIC_LATENCY_CEILING_MS:
        return None
    return numeric


def _end_to_end_latency_ms(response: RuntimeInferenceResponse, inspection: Any) -> float:
    end_to_end_ms = response.runtime_latency_ms
    latency_started_at = _value(inspection, "created_at", "started_at")
    if latency_started_at is not None:
        if latency_started_at.tzinfo is None:
            latency_started_at = latency_started_at.replace(tzinfo=UTC)
        elapsed_ms = (datetime.now(UTC) - latency_started_at).total_seconds() * 1000.0
        end_to_end_ms = max(end_to_end_ms, elapsed_ms)
    return end_to_end_ms


def _observe_execution_metrics(
    *,
    decision: str,
    execution_status: str,
    inference_ms: float | None,
    end_to_end_ms: float | None,
    provider: str | None = None,
) -> None:
    try:
        from backend.core.observability import prometheus_metrics  # noqa: PLC0415

        inference_ms = _metric_latency_ms(inference_ms)
        end_to_end_ms = _metric_latency_ms(end_to_end_ms)
        if inference_ms is not None:
            prometheus_metrics.crystal_inspection_inference_duration_seconds.observe(
                inference_ms / 1000.0
            )
            prometheus_metrics.crystal_inspection_provider_inference_duration_seconds.labels(
                provider=prometheus_metrics.crystal_provider_label(provider)
            ).observe(inference_ms / 1000.0)
        if end_to_end_ms is not None:
            prometheus_metrics.crystal_inspection_end_to_end_duration_seconds.observe(
                end_to_end_ms / 1000.0
            )
        prometheus_metrics.crystal_inspection_outcomes_total.labels(
            decision=decision, execution_status=execution_status
        ).inc()
    except Exception as exc:
        logger.warning("Inspection metrics export failed error_type=%s", type(exc).__name__)


async def _record_industrial_result(
    db: AsyncSession,
    *,
    inspection_id: str,
    status_value: str,
    decision: str,
    error_message: str | None = None,
) -> None:
    from backend.modules.crystal.integrations import service as industrial_service  # noqa: PLC0415

    await industrial_service.record_inspection_result(
        db,
        inspection_id=inspection_id,
        status=status_value,
        decision=decision,
        error_message=error_message,
    )


def _validate_rule_evaluation(
    request: runtime_contracts.RuntimeInferenceRequest,
    response: RuntimeInferenceResponse,
) -> None:
    """Reject missing, misordered, or decision-inconsistent rule outcomes."""
    if response.error_message:
        raise runtime_contracts.RuntimeContractError(
            "RUNTIME_CONTRACT_INVALID", "Runtime reported an error with a successful decision."
        )
    expected_rules = [InspectionRuleSchema.model_validate(rule) for rule in request.rules]
    results = response.rule_evaluation.results
    if [result.rule_type for result in results] != [rule.rule_type for rule in expected_rules]:
        raise runtime_contracts.RuntimeContractError(
            "RUNTIME_CONTRACT_INVALID",
            "Runtime rule outcomes do not match the requested rules.",
        )
    for rule, result in zip(expected_rules, results, strict=True):
        if result.decision_on_fail != rule.decision_on_fail:
            raise runtime_contracts.RuntimeContractError(
                "RUNTIME_CONTRACT_INVALID",
                "Runtime decision_on_fail does not match the requested rule.",
            )

    expected_decision = InspectionDecision.PASS
    for rule, result in zip(expected_rules, results, strict=True):
        if result.passed:
            continue
        if rule.decision_on_fail == "FAIL":
            expected_decision = InspectionDecision.FAIL
            break
        expected_decision = InspectionDecision.REVIEW
    if response.rule_evaluation.decision != expected_decision:
        raise runtime_contracts.RuntimeContractError(
            "RUNTIME_CONTRACT_INVALID",
            "Runtime decision is inconsistent with its rule outcomes.",
        )


async def create_inspection(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    model_version_id: str,
    filename: str,
    content: bytes,
    rules: list[InspectionRuleSchema],
    idempotency_key: str | None = None,
    content_type: str = "application/octet-stream",
    station_id: str | None = None,
    recipe_version_id: str | None = None,
    deployment_id: str | None = None,
    product_id: str | None = None,
    batch_id: str | None = None,
    industrial_sequence_id: str | None = None,
) -> CrystalInspection:
    """Compatibility entry point; the service owns the creation transaction."""
    return await InspectionService(db, version_getter=get_version).create_inspection(
        user_id=user_id,
        model_version_id=model_version_id,
        filename=filename,
        content=content,
        rules=rules,
        idempotency_key=idempotency_key,
        content_type=content_type,
        station_id=station_id,
        recipe_version_id=recipe_version_id,
        deployment_id=deployment_id,
        product_id=product_id,
        batch_id=batch_id,
        industrial_sequence_id=industrial_sequence_id,
    )


async def get_inspection(
    db: AsyncSession, *, user_id: str, inspection_id: str
) -> CrystalInspection:
    await authorize_crystal_operator(db, user_id)
    entity = await repository.get_inspection(db, inspection_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inspection not found.")
    return entity


async def list_inspections(db: AsyncSession, *, user_id: str) -> list[CrystalInspection]:
    await authorize_crystal_operator(db, user_id)
    return await repository.list_inspections(db)


async def persist_runtime_result(
    db: AsyncSession,
    inspection: CrystalInspection,
    response: RuntimeInferenceResponse,
    *,
    stage_manifest: dict | None = None,
) -> CrystalInspection:
    """Idempotently persist a legacy or versioned runtime response."""
    if inspection.execution_status in {
        ExecutionStatus.COMPLETED.value,
        ExecutionStatus.FAILED.value,
    }:
        return inspection
    is_error = response.decision == InspectionDecision.ERROR
    exec_status = ExecutionStatus.FAILED.value if is_error else ExecutionStatus.COMPLETED.value
    end_to_end_ms = _end_to_end_latency_ms(response, inspection)
    result = await repository.InspectionRepository(db).save_result(
        inspection=inspection,
        decision=response.decision.value,
        detections_json=_detection_dicts(response),
        rule_results_json=response.rule_outcomes,
        inference_latency_ms=response.inference_ms,
        end_to_end_latency_ms=end_to_end_ms,
        stage_results_json=response.stage_results,
        lineage_json=response.lineage,
        stage_manifest=stage_manifest,
    )
    if result is None:
        return inspection
    updated = await repository.update_inspection_result(
        db,
        inspection,
        execution_status=exec_status,
        decision=response.decision,
        detections_json=_detection_dicts(response),
        rule_outcomes_json=response.rule_outcomes,
        inference_ms=response.inference_ms,
        total_ms=end_to_end_ms,
        error_message=response.error_message,
        error_code="RUNTIME_EXECUTION_ERROR" if is_error else None,
        completed_at=datetime.now(UTC),
    )
    updated.error_code = "RUNTIME_EXECUTION_ERROR" if is_error else None
    updated.error_message = (
        (response.error_message or "Runtime execution failed.") if is_error else None
    )
    await _record_industrial_result(
        db,
        inspection_id=updated.id,
        status_value="failed" if is_error else "completed",
        decision=response.decision.value,
        error_message=updated.error_message,
    )
    await db.commit()
    _observe_execution_metrics(
        decision=response.decision.value,
        execution_status=exec_status,
        inference_ms=response.inference_ms,
        end_to_end_ms=end_to_end_ms,
        provider=response.lineage.get("provider"),
    )
    return updated


async def mark_inspection_failed(
    db: AsyncSession,
    inspection: CrystalInspection,
    error_message: str,
    error_code: str | None = None,
) -> CrystalInspection:
    """Mark an execution failure as FAILED/ERROR, never PASS."""
    if inspection.execution_status in {
        ExecutionStatus.COMPLETED.value,
        ExecutionStatus.FAILED.value,
    }:
        return inspection
    updated = await repository.update_inspection_result(
        db,
        inspection,
        execution_status=ExecutionStatus.FAILED.value,
        decision=InspectionDecision.ERROR.value,
        error_message=error_message,
        error_code=error_code,
        completed_at=datetime.now(UTC),
    )
    updated.error_code = error_code
    await _record_industrial_result(
        db,
        inspection_id=updated.id,
        status_value="failed",
        decision=InspectionDecision.ERROR.value,
        error_message=error_message,
    )
    await db.commit()
    return updated


async def cleanup_expired_evidence(
    db: AsyncSession,
    *,
    user_id: str,
    retention_days: int,
    limit: int = 100,
) -> int:
    """Delete expired object-storage evidence while retaining inspection trace rows."""
    await authorize_crystal_operator(db, user_id, editor=True)
    if retention_days < 1:
        raise HTTPException(status_code=422, detail="Retention days must be at least 1.")
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    from backend.modules.crystal.integrations.models import (  # noqa: PLC0415
        CrystalIndustrialDelivery,
        CrystalIndustrialTrigger,
        IndustrialDeliveryStatus,
    )

    unacknowledged_delivery = (
        select(CrystalIndustrialDelivery.id)
        .join(
            CrystalIndustrialTrigger,
            CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
        )
        .where(
            CrystalIndustrialTrigger.inspection_id == CrystalInspection.id,
            CrystalIndustrialDelivery.status != IndustrialDeliveryStatus.ACKNOWLEDGED.value,
        )
    )
    stmt = (
        workspace_select(CrystalInspection)
        .where(
            CrystalInspection.created_at <= cutoff,
            CrystalInspection.evidence_deleted_at.is_(None),
            ~unacknowledged_delivery.exists(),
        )
        .order_by(CrystalInspection.created_at.asc())
        .limit(limit)
    )
    items = list((await db.execute(stmt)).scalars().all())
    storage = ObjectStorage()
    deleted = 0
    for item in items:
        try:
            await _storage_delete(storage, item.image_storage_key)
            item.evidence_deleted_at = datetime.now(UTC)
            # Commit each item so a later storage failure cannot roll back an
            # earlier object deletion and leave its database row inconsistent.
            await db.commit()
            deleted += 1
        except Exception:
            await db.rollback()
            raise
    return deleted


def encode_history_cursor(inspection: CrystalInspection) -> str:
    """Encode a stable keyset cursor from the last row of a history page."""
    created_at = inspection.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    raw = f"{created_at.astimezone(UTC).isoformat()}|{inspection.id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_history_cursor(cursor: str) -> tuple[datetime, str]:
    """Decode and validate a stable inspection history keyset cursor."""
    try:
        padding = "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(cursor + padding).decode()
        created_at_raw, inspection_id = decoded.split("|", 1)
        created_at = datetime.fromisoformat(created_at_raw)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Invalid inspection history cursor.") from exc
    if created_at.tzinfo is None or not inspection_id:
        raise HTTPException(status_code=422, detail="Invalid inspection history cursor.")
    return created_at, inspection_id


class InspectionService:
    """Class-based inspection use cases and asynchronous execution."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        repo: Any = None,
        storage: Any = None,
        runtime_client: Any = None,
        version_getter: Any = None,
    ) -> None:
        self.db = db
        self.repo = repo or repository.InspectionRepository(db)
        self.storage = storage or ObjectStorage()
        if runtime_client is not None:
            self.runtime_client = runtime_client
        elif settings.CRYSTAL_PERSISTENT_RUNTIME_ENABLED:
            self.runtime_client = runtime_contracts.PersistentRuntimeClient()
        else:
            self.runtime_client = runtime_contracts.SubprocessRuntimeClient()
        self.registry_repository = registry_repository
        self.version_getter = version_getter or registry_repository.get_version

    async def create_inspection(  # noqa: PLR0913
        self,
        *,
        user_id: str,
        model_version_id: str,
        filename: str,
        content: bytes,
        content_type: str = "application/octet-stream",
        rules: Sequence[InspectionRuleSchema | dict[str, Any]],
        idempotency_key: str | None = None,
        station_id: str | None = None,
        recipe_version_id: str | None = None,
        deployment_id: str | None = None,
        product_id: str | None = None,
        batch_id: str | None = None,
        industrial_sequence_id: str | None = None,
    ) -> CrystalInspection:
        idempotency_key = _normalize_idempotency_key(idempotency_key)
        storage_key: str | None = None
        inspection: CrystalInspection | None = None
        try:
            inspection, storage_key = await self.create_inspection_in_transaction(
                user_id=user_id,
                model_version_id=model_version_id,
                filename=filename,
                content=content,
                content_type=content_type,
                rules=rules,
                idempotency_key=idempotency_key,
                station_id=station_id,
                recipe_version_id=recipe_version_id,
                deployment_id=deployment_id,
                product_id=product_id,
                batch_id=batch_id,
                industrial_sequence_id=industrial_sequence_id,
            )
            if inspection.execution_status == ExecutionStatus.QUEUED.value:
                await self.repo.ensure_dispatch_event(inspection.id)
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            await self.discard_uncommitted_upload(storage_key)
            existing = (
                await self.repo.get_by_idempotency_key(idempotency_key) if idempotency_key else None
            )
            if existing is None:
                if idempotency_key:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Inspection idempotency key conflicts with an existing request.",
                    ) from exc
                raise
            _, _, fingerprint = _validated_submission(
                user_id=user_id,
                model_version_id=model_version_id,
                filename=filename,
                content=content,
                content_type=content_type,
                rules=rules,
                station_id=station_id,
                recipe_version_id=recipe_version_id,
                deployment_id=deployment_id,
                product_id=product_id,
                batch_id=batch_id,
                industrial_sequence_id=industrial_sequence_id,
            )
            _assert_same_request(existing, fingerprint)
            inspection = existing
            if _value(existing, "status", "execution_status") == ExecutionStatus.QUEUED.value:
                await self.repo.ensure_dispatch_event(existing.id)
                await self.db.commit()
        except BaseException:
            await self.db.rollback()
            await self.discard_uncommitted_upload(storage_key)
            raise

        if inspection is None:
            raise RuntimeError("Inspection creation completed without an inspection record.")
        if inspection.execution_status == ExecutionStatus.QUEUED.value:
            await self.dispatch_inspection_outbox(inspection_id=inspection.id)
        return inspection

    async def create_inspection_in_transaction(  # noqa: PLR0913
        self,
        *,
        user_id: str,
        model_version_id: str,
        filename: str,
        content: bytes,
        rules: Sequence[InspectionRuleSchema | dict[str, Any]],
        content_type: str = "application/octet-stream",
        idempotency_key: str | None = None,
        station_id: str | None = None,
        recipe_version_id: str | None = None,
        deployment_id: str | None = None,
        product_id: str | None = None,
        batch_id: str | None = None,
        industrial_sequence_id: str | None = None,
    ) -> tuple[CrystalInspection, str | None]:
        """Validate, upload and flush an inspection without owning its transaction."""
        await authorize_crystal_operator(self.db, user_id, editor=True)
        validated, rules_json, fingerprint = _validated_submission(
            user_id=user_id,
            model_version_id=model_version_id,
            filename=filename,
            content=content,
            content_type=content_type,
            rules=rules,
            station_id=station_id,
            recipe_version_id=recipe_version_id,
            deployment_id=deployment_id,
            product_id=product_id,
            batch_id=batch_id,
            industrial_sequence_id=industrial_sequence_id,
        )
        idempotency_key = _normalize_idempotency_key(idempotency_key)
        if idempotency_key:
            existing = await self.repo.get_by_idempotency_key(idempotency_key)
            if existing is not None:
                _assert_same_request(existing, fingerprint)
                return existing, None
        await validate_inspection_links(
            self.db,
            model_version_id=model_version_id,
            station_id=station_id,
            recipe_version_id=recipe_version_id,
            deployment_id=deployment_id,
        )
        version = await self.version_getter(self.db, model_version_id)
        if version is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Model version not found.",
            )
        if version.status != ModelVersionStatus.APPROVED.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Model version must be 'approved' (current: '{version.status}').",
            )

        storage_key = f"crystal/inspections/{uuid4()}{validated.extension}"
        try:
            await _storage_put(
                self.storage, storage_key, content, content_type=validated.content_type
            )
            entity = await self.repo.create(
                model_version_id=model_version_id,
                station_id=station_id,
                recipe_version_id=recipe_version_id,
                deployment_id=deployment_id,
                product_id=product_id,
                batch_id=batch_id,
                industrial_sequence_id=industrial_sequence_id,
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint if idempotency_key else None,
                image_storage_key=storage_key,
                image_checksum=validated.checksum,
                original_filename=filename,
                image_content_type=validated.content_type,
                image_size_bytes=validated.size_bytes,
                rules_json=rules_json,
                runtime_metadata_json=dict(getattr(version, "metadata_json", {}) or {}),
                model_storage_key=version.storage_key,
                model_checksum=version.checksum,
                created_by_id=user_id,
            )
            await self.db.flush()
        except BaseException:
            await _discard_uploaded_image(self.storage, storage_key)
            raise

        return entity, storage_key

    async def discard_uncommitted_upload(self, storage_key: str | None) -> None:
        if storage_key is None:
            return
        try:
            referenced = await self.db.scalar(
                workspace_select(CrystalInspection)
                .where(CrystalInspection.image_storage_key == storage_key)
                .limit(1)
            )
        except Exception:
            logger.exception("Could not verify inspection evidence before cleanup")
            return
        if referenced is None:
            await _discard_uploaded_image(self.storage, storage_key)

    async def dispatch_inspection_outbox(
        self, *, limit: int = 100, inspection_id: str | None = None
    ) -> int:
        """Publish durable inspection dispatch events; failed publishes remain retryable."""
        events = await self.repo.claim_dispatch_events(limit=limit, inspection_id=inspection_id)
        if not events:
            return 0
        published = 0
        for event in events:
            try:
                await _publish_inspection(event.inspection_id)
            except Exception as exc:
                await self.repo.defer_dispatch(event, error_type=type(exc).__name__)
                logger.exception("Inspection dispatch failed inspection_id=%s", event.inspection_id)
            else:
                await self.repo.mark_dispatch_published(event)
                published += 1
        await self.db.commit()
        return published

    async def get_inspection(self, *, user_id: str, inspection_id: str) -> CrystalInspection:
        await authorize_crystal_operator(self.db, user_id)
        entity = await self.repo.get_by_id(inspection_id)
        if entity is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Inspection not found."
            )
        return entity

    async def get_evidence(
        self, *, user_id: str, inspection_id: str
    ) -> tuple[CrystalInspection, bytes]:
        """Return authorized source evidence for browser visualization."""
        inspection = await self.get_inspection(user_id=user_id, inspection_id=inspection_id)
        if getattr(inspection, "evidence_deleted_at", None) is not None:
            raise HTTPException(status_code=404, detail="Inspection evidence has expired.")
        content = await _storage_get(self.storage, inspection.image_storage_key)
        return inspection, content

    async def stream_evidence(
        self, *, user_id: str, inspection_id: str
    ) -> tuple[CrystalInspection, int | None, AsyncIterator[bytes]]:
        """Stream authorized source evidence in bounded chunks without full buffering."""
        inspection = await self.get_inspection(user_id=user_id, inspection_id=inspection_id)
        if getattr(inspection, "evidence_deleted_at", None) is not None:
            raise HTTPException(status_code=404, detail="Inspection evidence has expired.")
        content_length, stream = await _storage_stream(
            self.storage,
            inspection.image_storage_key,
            max_bytes=settings.STORAGE_MAX_OBJECT_BYTES,
        )
        return inspection, content_length, stream

    async def get_result(
        self, *, user_id: str, inspection_id: str
    ) -> tuple[CrystalInspection, Any]:
        inspection = await self.get_inspection(user_id=user_id, inspection_id=inspection_id)
        result = await self.repo.get_result(inspection_id)
        if (
            result is None
            and _value(inspection, "status", "execution_status") == ExecutionStatus.FAILED.value
            and _value(inspection, "decision") == InspectionDecision.ERROR.value
        ):
            result = CrystalInspectionResult(
                inspection_id=inspection.id,
                decision=InspectionDecision.ERROR.value,
                detections_json=_value(inspection, "detections_json", default=[]) or [],
                rule_results_json=_value(
                    inspection, "rule_results_json", "rule_outcomes_json", default=[]
                )
                or [],
                inference_latency_ms=_value(inspection, "inference_latency_ms", "inference_ms"),
                end_to_end_latency_ms=_value(inspection, "end_to_end_latency_ms", "total_ms"),
            )
        return inspection, result

    async def list_history(
        self,
        *,
        user_id: str,
        status: ExecutionStatus | None = None,
        decision: InspectionDecision | None = None,
        limit: int = 50,
        offset: int = 0,
        cursor: str | None = None,
    ) -> tuple[list[CrystalInspection], int, str | None]:
        await authorize_crystal_operator(self.db, user_id)
        filters: dict[str, Any] = {"limit": limit, "offset": offset}
        if status is not None:
            filters["status"] = status
        if decision is not None:
            filters["decision"] = decision
        if cursor is not None:
            cursor_created_at, cursor_id = decode_history_cursor(cursor)
            filters["cursor_created_at"] = cursor_created_at
            filters["cursor_id"] = cursor_id
        items, total, has_more = await self.repo.list_history(**filters)
        next_cursor = encode_history_cursor(items[-1]) if has_more and items else None
        return items, total, next_cursor

    async def recover_inspections(self, *, limit: int = 100) -> int:
        """Recover durable queued work and leases left by interrupted workers."""
        stale_before = datetime.now(UTC) - timedelta(
            seconds=settings.CRYSTAL_INSPECTION_LEASE_SECONDS
        )
        candidates = await self.repo.list_recoverable(stale_before=stale_before, limit=limit)
        pending: list[str] = []
        for inspection in candidates:
            current_status = _value(inspection, "status", "execution_status")
            if current_status == ExecutionStatus.RUNNING.value:
                attempt_count = _value(inspection, "attempt_count", default=0) or 0
                max_attempts = _value(inspection, "max_attempts", default=3) or 3
                if attempt_count >= max_attempts:
                    await self.repo.mark_failed(
                        inspection,
                        error_code="RETRY_EXHAUSTED",
                        error_message="Worker lost after the final inspection attempt.",
                    )
                    await _record_industrial_result(
                        self.db,
                        inspection_id=inspection.id,
                        status_value="failed",
                        decision=InspectionDecision.ERROR.value,
                        error_message="Worker lost after the final inspection attempt.",
                    )
                    continue
                await self.repo.requeue(
                    inspection,
                    error_code="WORKER_LOST",
                    error_message="Worker lost; inspection was requeued.",
                )
            elif current_status != ExecutionStatus.QUEUED.value:
                continue
            pending.append(inspection.id)
            await self.repo.requeue_dispatch_event(inspection.id)

        await self.db.commit()
        if pending:
            await self.dispatch_inspection_outbox(limit=limit)
        return len(pending)

    async def _execution_error(
        self, inspection_id: str, attempt_count: int, error: runtime_contracts.RuntimeContractError
    ) -> InspectionExecutionOutcome:
        await self.db.rollback()
        claimed = await self.repo.get_current_attempt(inspection_id, attempt_count)
        if claimed is None:
            return InspectionExecutionOutcome(inspection=await self.repo.get_by_id(inspection_id))
        max_attempts = claimed.max_attempts or 3
        if error.retryable and attempt_count < max_attempts:
            delay = min(2.0 ** max(0, attempt_count - 1), 30.0)
            await self.repo.mark_retry(claimed, error_code=error.code, error_message=str(error))
            await self.db.commit()
            return InspectionExecutionOutcome(inspection=claimed, retry_delay_seconds=delay)
        await self.repo.mark_failed(claimed, error_code=error.code, error_message=str(error))
        await _record_industrial_result(
            self.db,
            inspection_id=claimed.id,
            status_value="failed",
            decision=InspectionDecision.ERROR.value,
            error_message=str(error),
        )
        await self.db.commit()
        return InspectionExecutionOutcome(inspection=claimed)

    async def execute_inspection(  # noqa: C901, PLR0912, PLR0911, PLR0915
        self, inspection_id: str
    ) -> InspectionExecutionOutcome:
        inspection = await self.repo.get_by_id(inspection_id)
        if inspection is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Inspection not found."
            )
        current_status = _value(inspection, "status", "execution_status")
        if current_status in {ExecutionStatus.COMPLETED.value, ExecutionStatus.FAILED.value}:
            return InspectionExecutionOutcome(inspection=inspection)

        claimed = await self.repo.claim(inspection_id)
        if claimed is None:
            return InspectionExecutionOutcome(inspection=inspection)
        attempt_count = claimed.attempt_count
        await self.db.commit()

        try:
            version = await self.registry_repository.get_version(self.db, claimed.model_version_id)
            if version is None:
                await self.repo.mark_failed(
                    claimed,
                    error_code="MODEL_VERSION_NOT_FOUND",
                    error_message="Referenced model version not found.",
                )
                await _record_industrial_result(
                    self.db,
                    inspection_id=claimed.id,
                    status_value="failed",
                    decision=InspectionDecision.ERROR.value,
                    error_message="Referenced model version not found.",
                )
                await self.db.commit()
                return InspectionExecutionOutcome(inspection=claimed)
            if version.status != ModelVersionStatus.APPROVED.value:
                await self.repo.mark_failed(
                    claimed,
                    error_code="MODEL_VERSION_NOT_APPROVED",
                    error_message="Referenced model version is not approved.",
                )
                await _record_industrial_result(
                    self.db,
                    inspection_id=claimed.id,
                    status_value="failed",
                    decision=InspectionDecision.ERROR.value,
                    error_message="Referenced model version is not approved.",
                )
                await self.db.commit()
                return InspectionExecutionOutcome(inspection=claimed)

            if claimed.model_checksum and claimed.model_checksum != version.checksum:
                raise runtime_contracts.RuntimeContractError(
                    "MODEL_LINEAGE_MISMATCH", "Model checksum changed after inspection submission."
                )
            if claimed.model_storage_key and claimed.model_storage_key != version.storage_key:
                raise runtime_contracts.RuntimeContractError(
                    "MODEL_LINEAGE_MISMATCH", "Model artifact changed after inspection submission."
                )
            image_bytes = await _storage_get(self.storage, claimed.image_storage_key)
            model_storage_key = version.storage_key or _value(claimed, "model_storage_key")
            model_bytes = await _storage_get(self.storage, model_storage_key)
            if hashlib.sha256(image_bytes).hexdigest() != claimed.image_checksum:
                raise runtime_contracts.RuntimeContractError(
                    "EVIDENCE_CHECKSUM_MISMATCH",
                    "Inspection image checksum does not match stored evidence.",
                )
            if version.checksum and hashlib.sha256(model_bytes).hexdigest() != version.checksum:
                raise runtime_contracts.RuntimeContractError(
                    "MODEL_CHECKSUM_MISMATCH",
                    "Model artifact checksum does not match the registered version.",
                )

            raw_runtime_metadata = _value(claimed, "runtime_metadata_json", default={}) or {}
            if not raw_runtime_metadata:
                raw_runtime_metadata = getattr(version, "metadata_json", {}) or {}
            runtime_metadata = _validated_runtime_metadata(
                raw_runtime_metadata, self.runtime_client
            )
            stage_execution = await build_stage_execution(
                self.db,
                inspection=claimed,
                primary_version=version,
                storage_get=lambda key: _storage_get(self.storage, key),
                runtime_metadata=runtime_metadata,
            )
            stage_manifest, stage_artifacts = stage_execution or (None, {})
            if stage_manifest is not None:
                runtime_metadata = {
                    **runtime_metadata,
                    "model_id": stage_manifest["model_id"],
                }
            request = runtime_contracts.RuntimeInferenceRequest(
                inspection_id=claimed.id,
                model_version_id=version.id,
                model_version=_value(version, "version")
                or _value(claimed, "model_version", default=""),
                image_storage_key=claimed.image_storage_key,
                image_checksum=claimed.image_checksum,
                image_content_type=_value(
                    claimed, "image_content_type", default="application/octet-stream"
                ),
                model_storage_key=model_storage_key,
                model_checksum=version.checksum,
                runtime=runtime_metadata,
                rules=list(_value(claimed, "rules_json", default=[]) or []),
                stage_manifest=stage_manifest,
            )
            runtime_client = self.runtime_client
            if stage_manifest is not None and isinstance(
                runtime_client, runtime_contracts.PersistentRuntimeClient
            ):
                # Stage execution has its own artifact and lineage contract.
                # Keep it on the existing CLI until the IPC path supports it.
                runtime_client = runtime_contracts.SubprocessRuntimeClient()
            if stage_manifest is None:
                response = await runtime_client.infer(
                    request,
                    image_bytes=image_bytes,
                    model_bytes=model_bytes,
                    attempt_generation=attempt_count,
                    deadline_seconds=float(settings.CRYSTAL_RUNTIME_TIMEOUT_SECONDS),
                )
            else:
                response = await runtime_client.infer(
                    request,
                    image_bytes=image_bytes,
                    model_bytes=model_bytes,
                    stage_artifacts=stage_artifacts,
                    attempt_generation=attempt_count,
                    deadline_seconds=float(settings.CRYSTAL_RUNTIME_TIMEOUT_SECONDS),
                )
            expected_model_id = str(request.runtime.get("model_id", request.model_version_id))
            if (
                response.contract_version != request.contract_version
                or response.inspection_id != request.inspection_id
                or response.model_version_id != request.model_version_id
                or response.model_version != request.model_version
                or (response.model_id is not None and response.model_id != expected_model_id)
            ):
                raise runtime_contracts.RuntimeContractError(
                    "RUNTIME_CONTRACT_INVALID",
                    "Runtime response identifiers do not match the request.",
                )
            decision = response.rule_evaluation.decision
            end_to_end_ms = _end_to_end_latency_ms(response, claimed)
            if decision == InspectionDecision.ERROR:
                error_message = response.error_message or "Runtime execution failed."
                result = await self.repo.save_result(
                    inspection=claimed,
                    decision=decision.value,
                    detections_json=_detection_dicts(response),
                    rule_results_json=[
                        item.model_dump(mode="json") for item in response.rule_evaluation.results
                    ],
                    inference_latency_ms=response.inference_latency_ms,
                    end_to_end_latency_ms=end_to_end_ms,
                    stage_results_json=response.stage_results,
                    lineage_json=response.lineage,
                    stage_manifest=stage_manifest,
                )
                if result is None:
                    return InspectionExecutionOutcome(
                        inspection=await self.repo.get_by_id(inspection_id)
                    )
                await self.repo.mark_failed(
                    claimed,
                    error_code="RUNTIME_EXECUTION_ERROR",
                    error_message=error_message,
                    inference_latency_ms=response.inference_latency_ms,
                    end_to_end_latency_ms=end_to_end_ms,
                )
                await _record_industrial_result(
                    self.db,
                    inspection_id=claimed.id,
                    status_value="failed",
                    decision=decision.value,
                    error_message=error_message,
                )
                await self.db.commit()
                _observe_execution_metrics(
                    decision=decision.value,
                    execution_status=ExecutionStatus.FAILED.value,
                    inference_ms=response.inference_latency_ms,
                    end_to_end_ms=end_to_end_ms,
                    provider=response.lineage.get("provider"),
                )
                return InspectionExecutionOutcome(inspection=claimed, result=result)
            _validate_rule_evaluation(request, response)

            result = await self.repo.save_result(
                inspection=claimed,
                decision=decision.value,
                detections_json=_detection_dicts(response),
                rule_results_json=[
                    item.model_dump(mode="json") for item in response.rule_evaluation.results
                ],
                inference_latency_ms=response.inference_latency_ms,
                end_to_end_latency_ms=end_to_end_ms,
                stage_results_json=response.stage_results,
                lineage_json=response.lineage,
                stage_manifest=stage_manifest,
            )
            if result is None:
                return InspectionExecutionOutcome(
                    inspection=await self.repo.get_by_id(inspection_id)
                )
            await self.repo.mark_completed(
                claimed,
                decision=decision.value,
                inference_latency_ms=response.inference_latency_ms,
                end_to_end_latency_ms=end_to_end_ms,
                error_code=None,
                error_message=None,
            )
            await _record_industrial_result(
                self.db,
                inspection_id=claimed.id,
                status_value="completed",
                decision=decision.value,
            )
            await self.db.commit()
            _observe_execution_metrics(
                decision=decision.value,
                execution_status=ExecutionStatus.COMPLETED.value,
                inference_ms=response.inference_latency_ms,
                end_to_end_ms=end_to_end_ms,
                provider=response.lineage.get("provider"),
            )
            return InspectionExecutionOutcome(inspection=claimed, result=result)
        except runtime_contracts.RuntimeContractError as exc:
            return await self._execution_error(inspection_id, attempt_count, exc)
        except Exception:  # defensive worker boundary
            logger.exception("Inspection execution failed inspection_id=%s", inspection_id)
            return await self._execution_error(
                inspection_id,
                attempt_count,
                runtime_contracts.RuntimeContractError(
                    "RUNTIME_EXECUTION_FAILED", "Inspection execution failed."
                ),
            )
