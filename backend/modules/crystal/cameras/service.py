"""Camera management and standalone-runtime control-plane use cases."""

import asyncio
import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.analytics.models import CrystalTrackingEvent
from backend.modules.crystal.calibration import service as calibration_service
from backend.modules.crystal.cameras.health import camera_connection_state
from backend.modules.crystal.cameras.models import (
    CameraSourceType,
    CameraStatus,
    CrystalCamera,
    CrystalCameraEvent,
)
from backend.modules.crystal.cameras.repository import CameraRepository
from backend.modules.crystal.cameras.rtsp_policy import (
    RTSPPolicyUnavailable,
    RTSPValidationError,
    validate_rtsp_source,
)
from backend.modules.crystal.cameras.schemas import (
    MAX_PREVIEW_BYTES,
    CameraHealthResponse,
    RuntimeEventRequest,
    RuntimeEventResponse,
    RuntimeEventResult,
    RuntimeHeartbeatRequest,
    RuntimeRecipeResponse,
    _validate_source_config,
)
from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    ExecutionStatus,
    InspectionDecision,
)
from backend.modules.crystal.inspections.repository import InspectionRepository
from backend.modules.crystal.inspections.service import (
    discard_runtime_evidence,
    store_runtime_evidence,
)
from backend.modules.crystal.inspections.stages import build_recipe_stage_manifest
from backend.modules.crystal.model_registry.models import (
    CrystalModel,
    CrystalModelVersion,
    ModelVersionStatus,
)
from backend.modules.crystal.model_registry.service import load_model_artifact
from backend.modules.crystal.models import CRYSTAL_WORKSPACE_ID
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.recipes.eligibility import validate_camera_recipe
from backend.modules.crystal.recipes.models import (
    CrystalDeployment,
    CrystalRecipe,
    CrystalRecipeVersion,
    DeploymentStatus,
    RecipeVersionStatus,
)
from backend.modules.crystal.repository import workspace_get, workspace_select
from backend.modules.crystal.stations.models import CrystalStation

logger = logging.getLogger(__name__)

_PRIVATE_CACHE_CONTROL = "private, max-age=300"
_MIN_JPEG_BYTES = 4
_MAX_USB_DEVICE_INDEX = 255
_MAX_RUNTIME_TOKEN_LENGTH = 256
_LOCAL_PREVIEW_FALLBACK_DIR = Path(settings.STORAGE_LOCAL_ROOT) / "crystal-camera-previews"
_CAMERA_COUNTER_METRICS = {
    "frames_acquired": "crystal_camera_frames_acquired_total",
    "frames_inferred": "crystal_camera_frames_inferred_total",
    "frames_dropped": "crystal_camera_frames_dropped_total",
    "missed_triggers": "crystal_camera_missed_triggers_total",
    "trigger_timeouts": "crystal_camera_trigger_timeouts_total",
}


def _health_count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


@dataclass(frozen=True)
class _RecipeContext:
    station: Any
    deployment: Any
    recipe_version: Any
    recipe: Any
    model_version: Any
    model: Any


@dataclass
class _EventContext:
    model_version: Any = None
    model: Any = None
    recipe_version: Any = None
    recipe: Any = None
    deployment: Any = None


def hash_runtime_token(token: str) -> str:
    """Hash a high-entropy bearer token; the raw token is never persisted."""
    if not token:
        raise ValueError("Runtime token must not be empty.")
    return hashlib.sha256(token.encode()).hexdigest()


def runtime_deployment_generation(deployment: Any, recipe_version: Any, model_version: Any) -> str:
    """Build an opaque generation token without adding a database column."""
    activated_at = getattr(deployment, "activated_at", None)
    if activated_at is not None and hasattr(activated_at, "isoformat"):
        activated_at = activated_at.isoformat()
    payload = {
        "deployment_id": deployment.id,
        "activated_at": activated_at,
        "recipe_version_id": recipe_version.id,
        "recipe_checksum": recipe_version.checksum,
        "model_version_id": model_version.id,
        "model_checksum": model_version.checksum,
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def event_payload_hash(event: RuntimeEventRequest) -> str:
    """Hash the complete event body to reject reuse of an event id with new data."""
    payload = json.dumps(
        event.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def decode_preview(value: str, *, max_bytes: int = MAX_PREVIEW_BYTES) -> bytes:
    """Decode a bounded base64 JPEG without involving an image library."""
    if not value or max_bytes < 1:
        raise HTTPException(status_code=400, detail="Preview must be a non-empty JPEG.")
    try:
        content = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Preview must be valid base64 JPEG.") from exc
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail="Camera preview exceeds the size limit.")
    if (
        len(content) < _MIN_JPEG_BYTES
        or not content.startswith(b"\xff\xd8\xff")
        or not content.endswith(b"\xff\xd9")
    ):
        raise HTTPException(status_code=400, detail="Preview must contain JPEG data.")
    return content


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
    root = _LOCAL_PREVIEW_FALLBACK_DIR.resolve()
    target = (root / storage_key).resolve()
    if root not in target.parents:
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
    if getattr(storage, "is_configured", False):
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
    if getattr(storage, "is_configured", False):
        return await storage.download_bytes(storage_key)
    target = _local_path(storage_key)
    if not target.exists():
        raise HTTPException(status_code=404, detail="Camera preview not found.")
    return await asyncio.to_thread(target.read_bytes)


async def _storage_delete(storage: Any, storage_key: str | None) -> None:
    if not storage_key:
        return
    with contextlib.suppress(Exception):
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
        with contextlib.suppress(FileNotFoundError):
            await asyncio.to_thread(_local_path(storage_key).unlink)


def _camera_status_from_runtime(value: str | None) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"error", "failed"}:
        return CameraStatus.ERROR.value
    if normalized in {"offline", "reconnecting", "disconnected", "stopped"}:
        return CameraStatus.OFFLINE.value
    if normalized in {"running", "idle", "active", "connected"}:
        return CameraStatus.ACTIVE.value
    return CameraStatus.INACTIVE.value


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _source_type(value: str | CameraSourceType) -> CameraSourceType:
    try:
        return CameraSourceType(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid camera source type.") from exc


def _source_config(value: dict[str, Any]) -> dict[str, Any]:
    try:
        return _validate_source_config(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _camera_source_config(
    source_type: str | CameraSourceType, value: dict[str, Any]
) -> dict[str, Any]:
    config = _source_config(value)
    kind = _source_type(source_type)
    if kind == CameraSourceType.USB:
        device = config.get("device", config.get("device_index", 0))
        if (
            not isinstance(device, int)
            or isinstance(device, bool)
            or not 0 <= device <= _MAX_USB_DEVICE_INDEX
        ):
            raise HTTPException(
                status_code=422, detail="USB camera device index must be between 0 and 255."
            )
    elif kind == CameraSourceType.RTSP:
        try:
            return validate_rtsp_source(
                config,
                allowed_endpoints=settings.CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS,
                allowed_ips=settings.CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS,
                egress_policy=settings.CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY,
            )
        except RTSPPolicyUnavailable as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        except RTSPValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    elif kind == CameraSourceType.MP4:
        path = str(config.get("path", "")).strip()
        if not path or "\x00" in path or ".." in Path(path).parts:
            raise HTTPException(status_code=422, detail="MP4 source must be a safe local path.")
    return config


def _result_values(event: RuntimeEventRequest) -> dict[str, Any]:
    result = event.result
    evaluation = result.rule_evaluation
    error_message = result.error_message
    if evaluation is None:
        decision = InspectionDecision.ERROR
        error_message = error_message or "Runtime rule evaluation is missing."
        rule_results: list[dict[str, Any]] = []
    else:
        decision = evaluation.decision
        rule_results = [item.model_dump(mode="json") for item in evaluation.results]
    return {
        "decision": decision,
        "detections_json": [item.model_dump(mode="json") for item in result.detections],
        "rule_results_json": rule_results,
        "inference_latency_ms": result.inference_latency_ms,
        "end_to_end_latency_ms": result.end_to_end_latency_ms,
        "stage_results_json": [
            item.model_dump(mode="json", exclude_none=True) for item in result.stage_results
        ],
        "lineage_json": result.lineage.model_dump(
            mode="json", exclude_none=True, exclude_defaults=True
        ),
        "error_message": error_message,
    }


def _metric_delta(previous: dict[str, Any], current: dict[str, Any], key: str) -> float:
    old_value = previous.get(key, 0)
    new_value = current.get(key, 0)
    if not isinstance(old_value, (int, float)) or not isinstance(new_value, (int, float)):
        return 0
    if new_value < old_value:
        return float(new_value)  # Runtime counter reset; count the new cumulative value.
    return max(0.0, float(new_value - old_value))


def _observe_camera_health(
    camera: CrystalCamera,
    previous_metrics: dict[str, Any],
    *,
    heartbeat: bool = False,
    event_status: str | None = None,
) -> None:
    """Export bounded aggregate signals without high-cardinality camera labels."""
    try:
        from backend.core.observability import prometheus_metrics  # noqa: PLC0415

        current = dict(camera.health_json or {})
        from backend.modules.crystal import operational_metrics  # noqa: PLC0415

        operational_metrics.observe_runtime_health(camera.id, current, previous_metrics)
        for key, metric_name in _CAMERA_COUNTER_METRICS.items():
            delta = _metric_delta(previous_metrics, current, key)
            if delta:
                getattr(prometheus_metrics, metric_name).inc(delta)
        fps = current.get("fps")
        if isinstance(fps, (int, float)):
            prometheus_metrics.crystal_camera_fps_observed.observe(float(fps))
        if heartbeat:
            prometheus_metrics.crystal_camera_heartbeats_total.inc()
        if event_status is not None:
            prometheus_metrics.crystal_camera_events_total.labels(status=event_status).inc()
    except Exception as exc:
        logger.warning("Camera metrics export failed error_type=%s", type(exc).__name__)


def _observe_camera_execution_metrics(inspection: Any, event: RuntimeEventRequest) -> None:
    """Export a committed runtime result without mixing inference and total latency."""
    try:
        from backend.modules.crystal.inspections.service import (  # noqa: PLC0415
            _metric_latency_ms,
            _observe_execution_metrics,
        )

        values = _result_values(event)
        inference_ms = _metric_latency_ms(values["inference_latency_ms"])
        reported_end_to_end_ms = _metric_latency_ms(values["end_to_end_latency_ms"])
        decision = values["decision"]
        decision_value = getattr(decision, "value", decision)
        starts = [event.acquired_at]
        starts.extend(
            value
            for value in (
                getattr(inspection, "created_at", None),
                getattr(inspection, "started_at", None),
            )
            if isinstance(value, datetime)
        )
        started_at = min(_as_utc(value) for value in starts)
        elapsed_ms = max(0.0, (datetime.now(UTC) - started_at).total_seconds() * 1000.0)
        end_to_end_ms = _metric_latency_ms(max(reported_end_to_end_ms or 0.0, elapsed_ms))
        _observe_execution_metrics(
            decision=decision_value,
            execution_status=getattr(inspection, "execution_status", None)
            or (
                ExecutionStatus.FAILED.value
                if decision_value == InspectionDecision.ERROR.value
                else ExecutionStatus.COMPLETED.value
            ),
            inference_ms=inference_ms,
            end_to_end_ms=end_to_end_ms,
            provider=values["lineage_json"].get("provider"),
        )
    except Exception as exc:
        logger.warning("Camera execution metrics export failed error_type=%s", type(exc).__name__)


class CameraService:
    """Coordinate camera CRUD, runtime authentication, and event persistence."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        repo: Any = None,
        storage: Any = None,
        inspection_repo: Any = None,
    ) -> None:
        self.db = db
        self.repo = repo or CameraRepository(db)
        self.storage = storage or ObjectStorage()
        self.inspection_repo = inspection_repo or InspectionRepository(db)

    async def _station_for_project(self, station_id: str) -> CrystalStation:
        station = await workspace_get(self.db, CrystalStation, station_id)
        if station is None:
            raise HTTPException(status_code=404, detail="Station not found.")
        return station

    async def _station_for_camera(self, camera: CrystalCamera, *, required: bool) -> Any:
        station = await workspace_get(self.db, CrystalStation, camera.station_id)
        if station is None:
            if required:
                raise HTTPException(status_code=404, detail="Camera station not found.")
            return None
        return station

    async def _load_model(self, version_id: str, *, required: bool) -> tuple[Any, Any] | None:
        version = await workspace_get(self.db, CrystalModelVersion, version_id)
        if version is None:
            if required:
                raise HTTPException(status_code=404, detail="Model version not found.")
            return None
        model = await workspace_get(self.db, CrystalModel, version.model_id)
        if model is None:
            if required:
                raise HTTPException(status_code=404, detail="Model version not found.")
            return None
        if version.status != ModelVersionStatus.APPROVED.value:
            if required:
                raise HTTPException(
                    status_code=409, detail="Runtime recipes require an approved model version."
                )
            return None
        return version, model

    async def _load_recipe(self, version_id: str, *, required: bool) -> tuple[Any, Any] | None:
        version = await workspace_get(self.db, CrystalRecipeVersion, version_id)
        if version is None:
            if required:
                raise HTTPException(status_code=404, detail="Recipe version not found.")
            return None
        recipe = await workspace_get(self.db, CrystalRecipe, version.recipe_id)
        if recipe is None:
            if required:
                raise HTTPException(status_code=404, detail="Recipe version not found.")
            return None
        if version.status != RecipeVersionStatus.PUBLISHED.value:
            if required:
                raise HTTPException(
                    status_code=409, detail="Runtime recipes require a published recipe version."
                )
            return None
        return version, recipe

    async def _active_recipe(
        self, camera: CrystalCamera, *, required: bool
    ) -> _RecipeContext | None:
        station = await self._station_for_camera(camera, required=required)
        if station is None:
            return None
        deployment = (
            await self.db.execute(
                workspace_select(CrystalDeployment).where(
                    CrystalDeployment.station_id == camera.station_id,
                    CrystalDeployment.status == DeploymentStatus.ACTIVE.value,
                )
            )
        ).scalar_one_or_none()
        if deployment is None:
            if required:
                raise HTTPException(
                    status_code=409, detail="Camera station has no active deployment."
                )
            return None
        loaded_recipe = await self._load_recipe(deployment.recipe_version_id, required=required)
        if loaded_recipe is None:
            return None
        recipe_version, recipe = loaded_recipe
        await validate_camera_recipe(self.db, recipe_version, camera)
        loaded_model = await self._load_model(recipe_version.model_version_id, required=required)
        if loaded_model is None:
            return None
        model_version, model = loaded_model
        return _RecipeContext(
            station=station,
            deployment=deployment,
            recipe_version=recipe_version,
            recipe=recipe,
            model_version=model_version,
            model=model,
        )

    async def _find_model_by_result(
        self, _camera: CrystalCamera, event: RuntimeEventRequest
    ) -> tuple[Any, Any] | None:
        statement = (
            workspace_select(CrystalModelVersion)
            .where(
                CrystalModelVersion.version == event.result.model_version,
                or_(
                    CrystalModelVersion.model_id == event.result.model_id,
                    CrystalModelVersion.id == event.result.model_id,
                ),
            )
            .limit(2)
        )
        versions = list((await self.db.execute(statement)).scalars().all())
        for version in versions:
            loaded = await self._load_model(version.id, required=False)
            if loaded is not None:
                return loaded
        return None

    async def list_cameras(
        self,
        *,
        user_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[CrystalCamera]:
        await authorize_crystal_operator(self.db, user_id)
        return await self.repo.list_all(limit=limit, offset=offset)

    async def create_camera(
        self,
        *,
        user_id: str,
        station_id: str,
        name: str,
        source_type: str | CameraSourceType,
        source_config: dict[str, Any],
    ) -> CrystalCamera:
        await authorize_crystal_operator(self.db, user_id, editor=True)
        await self._station_for_project(station_id)
        entity = CrystalCamera(
            station_id=station_id,
            name=name,
            source_type=_source_type(source_type).value,
            source_config_json=_camera_source_config(source_type, source_config),
            status=CameraStatus.OFFLINE.value,
            created_by_id=user_id,
        )
        self.db.add(entity)
        try:
            await self.db.flush()
            await AuditRepository(self.db).log(
                "crystal.camera.created",
                user_id=user_id,
                resource_type="crystal_camera",
                resource_id=entity.id,
                metadata={"station_id": station_id},
            )
            await self.db.commit()
            await self.db.refresh(entity)
            return entity
        except IntegrityError as exc:
            await self.db.rollback()
            raise HTTPException(status_code=409, detail="Camera could not be created.") from exc

    async def register_runtime(
        self,
        *,
        user_id: str,
        station_id: str,
        name: str,
        source_type: str | CameraSourceType,
        source_config: dict[str, Any],
        camera_id: str | None = None,
    ) -> tuple[CrystalCamera, str]:
        await authorize_crystal_operator(self.db, user_id, editor=True)
        await self._station_for_project(station_id)
        token = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        normalized_type = _source_type(source_type).value
        normalized_config = _camera_source_config(source_type, source_config)
        if camera_id is not None:
            entity = await self.repo.get_by_id(camera_id)
            if entity is None or entity.created_by_id != user_id:
                raise HTTPException(status_code=404, detail="Camera not found.")
            if entity.status == CameraStatus.INACTIVE.value:
                raise HTTPException(status_code=409, detail="Camera is inactive.")
            if (
                entity.station_id != station_id
                or entity.name != name
                or entity.source_type != normalized_type
                or entity.source_config_json != normalized_config
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Camera registration does not match the existing camera configuration.",
                )
            entity.token_hash = hash_runtime_token(token)
            entity.token_created_at = now
            entity.updated_at = now
            try:
                await self.db.flush()
                await AuditRepository(self.db).log(
                    "crystal.camera.runtime_registered",
                    user_id=user_id,
                    resource_type="crystal_camera",
                    resource_id=entity.id,
                    metadata={"station_id": station_id, "attached": True},
                )
                await self.db.commit()
                await self.db.refresh(entity)
                return entity, token
            except IntegrityError as exc:
                await self.db.rollback()
                raise HTTPException(
                    status_code=409, detail="Camera could not be registered."
                ) from exc
        entity = CrystalCamera(
            station_id=station_id,
            name=name,
            source_type=normalized_type,
            source_config_json=normalized_config,
            status=CameraStatus.OFFLINE.value,
            token_hash=hash_runtime_token(token),
            token_created_at=now,
            created_by_id=user_id,
        )
        self.db.add(entity)
        try:
            await self.db.flush()
            await AuditRepository(self.db).log(
                "crystal.camera.runtime_registered",
                user_id=user_id,
                resource_type="crystal_camera",
                resource_id=entity.id,
                metadata={"station_id": station_id},
            )
            await self.db.commit()
            await self.db.refresh(entity)
            return entity, token
        except IntegrityError as exc:
            await self.db.rollback()
            raise HTTPException(status_code=409, detail="Camera could not be registered.") from exc

    async def get_camera(self, *, user_id: str, camera_id: str) -> CrystalCamera:
        await authorize_crystal_operator(self.db, user_id)
        entity = await self.repo.get_by_id(camera_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Camera not found.")
        return entity

    async def update_camera(self, *, user_id: str, camera_id: str, **changes: Any) -> CrystalCamera:
        await authorize_crystal_operator(self.db, user_id, editor=True)
        entity = await self.get_camera(user_id=user_id, camera_id=camera_id)
        if changes.get("station_id") is not None:
            await self._station_for_project(changes["station_id"])
        for key, raw_value in changes.items():
            if raw_value is None:
                continue
            value = raw_value
            if key == "source_type":
                value = _source_type(value).value
            elif key == "source_config":
                effective_type = changes.get("source_type", entity.source_type)
                value = _camera_source_config(effective_type, value)
            elif key == "status":
                value = str(value)
            setattr(entity, "source_config_json" if key == "source_config" else key, value)
        await self.db.flush()
        await AuditRepository(self.db).log(
            "crystal.camera.updated",
            user_id=user_id,
            resource_type="crystal_camera",
            resource_id=entity.id,
        )
        await self.db.commit()
        await self.db.refresh(entity)
        return entity

    async def delete_camera(self, *, user_id: str, camera_id: str) -> None:
        await authorize_crystal_operator(self.db, user_id, editor=True)
        entity = await self.get_camera(user_id=user_id, camera_id=camera_id)
        preview_key = entity.preview_storage_key
        await self.db.delete(entity)
        await AuditRepository(self.db).log(
            "crystal.camera.deleted",
            user_id=user_id,
            resource_type="crystal_camera",
            resource_id=entity.id,
        )
        await self.db.commit()
        try:
            from backend.modules.crystal import operational_metrics  # noqa: PLC0415

            operational_metrics.forget_runtime_health(entity.id)
        except Exception as exc:
            logger.warning("Camera metrics cleanup failed error_type=%s", type(exc).__name__)
        await self._discard_unreferenced_preview(preview_key)

    async def authenticate_runtime(self, token: str) -> CrystalCamera:
        if not token or len(token) > _MAX_RUNTIME_TOKEN_LENGTH:
            raise HTTPException(status_code=401, detail="Runtime authentication required.")
        token_hash = hash_runtime_token(token)
        camera = await self.repo.get_by_token_hash(token_hash)
        if (
            camera is None
            or not camera.token_hash
            or not hmac.compare_digest(camera.token_hash, token_hash)
        ):
            raise HTTPException(status_code=401, detail="Invalid runtime token.")
        if camera.status == CameraStatus.INACTIVE.value:
            raise HTTPException(status_code=409, detail="Camera is inactive.")
        await authorize_crystal_operator(self.db, camera.created_by_id, editor=True)
        return camera

    async def heartbeat(
        self, camera: CrystalCamera, payload: RuntimeHeartbeatRequest
    ) -> CrystalCamera:
        camera = await self._refresh_event_camera(camera.id, camera.token_hash, camera.station_id)
        previous_metrics = dict(camera.health_json or {})
        now = datetime.now(UTC)
        camera.last_heartbeat_at = now
        camera.status = _camera_status_from_runtime(payload.status)
        camera.health_json = payload.metrics.model_dump(mode="json")
        camera.updated_at = now
        await self.db.flush()
        await self.db.commit()
        _observe_camera_health(camera, previous_metrics, heartbeat=True)
        return camera

    async def get_recipe(self, camera: CrystalCamera) -> RuntimeRecipeResponse:
        context = await self._active_recipe(camera, required=True)
        if context is None:  # pragma: no cover - required=True returns or raises
            raise HTTPException(status_code=409, detail="No active runtime recipe.")
        return RuntimeRecipeResponse(
            camera_id=camera.id,
            station_id=context.station.id,
            deployment_id=context.deployment.id,
            recipe_id=context.recipe.id,
            recipe_version_id=context.recipe_version.id,
            model_id=context.model.id,
            model_version_id=context.model_version.id,
            recipe_version=context.recipe_version.version,
            model_version=context.model_version.version,
            checksum=context.recipe_version.checksum,
            deployment_generation=runtime_deployment_generation(
                context.deployment, context.recipe_version, context.model_version
            ),
            model_checksum=context.model_version.checksum,
            rules=list(context.recipe_version.rules_json or []),
            preprocessing=dict(context.recipe_version.preprocessing_json or {}),
            regions_of_interest=list(context.recipe_version.regions_of_interest_json or []),
            timeout_settings=dict(context.recipe_version.timeout_settings_json or {}),
            evidence_retention=dict(context.recipe_version.evidence_retention_json or {}),
            stages=list(getattr(context.recipe_version, "stages_json", None) or []),
            model_metadata=dict(getattr(context.model_version, "metadata_json", None) or {}),
            tracking_zones=list(
                (getattr(context.station, "config_json", None) or {}).get("tracking_zones", [])
                or []
            ),
        )

    @staticmethod
    def _runtime_stage_values(context: _RecipeContext, key: str) -> list[dict]:
        values: list[dict] = []
        for stage in getattr(context.recipe_version, "stages_json", None) or []:
            if key == "artifacts":
                artifacts = stage.get("artifacts")
                if artifacts is None and stage.get("artifact") is not None:
                    artifacts = [stage["artifact"]]
                values.extend(item for item in artifacts or [] if isinstance(item, dict))
            elif isinstance(stage.get("calibration"), dict):
                values.append(stage["calibration"])
        return values

    async def get_runtime_artifact(
        self, camera: CrystalCamera, model_version_id: str
    ) -> tuple[Any, bytes]:
        """Deliver only an approved artifact referenced by the active recipe."""

        context = await self._active_recipe(camera, required=True)
        if context is None:
            raise HTTPException(status_code=404, detail="No active recipe.")
        allowed = {context.model_version.id}
        allowed.update(
            artifact.get("model_version_id")
            for artifact in self._runtime_stage_values(context, "artifacts") or []
            if artifact.get("model_version_id")
        )
        if model_version_id not in allowed:
            raise HTTPException(status_code=403, detail="Artifact is not in the active recipe.")
        loaded = await self._load_model(model_version_id, required=True)
        if loaded is None:
            raise HTTPException(status_code=404, detail="Model artifact not found.")
        version, _model = loaded
        content = await load_model_artifact(version.storage_key)
        return version, content

    async def get_runtime_calibration(self, camera: CrystalCamera, calibration_id: str):
        """Deliver an approved calibration referenced by the active recipe."""

        context = await self._active_recipe(camera, required=True)
        if context is None:
            raise HTTPException(status_code=404, detail="No active recipe.")
        allowed = {
            value.get("calibration_version_id") or value.get("id")
            for value in self._runtime_stage_values(context, "calibration") or []
        }
        if calibration_id not in allowed:
            raise HTTPException(status_code=403, detail="Calibration is not in the active recipe.")
        return await calibration_service.get_approved_calibration_record(
            self.db, calibration_id=calibration_id
        )

    async def get_health(self, camera: CrystalCamera) -> CameraHealthResponse:
        metrics = dict(camera.health_json or {})
        last_heartbeat = camera.last_heartbeat_at
        connection_status, stale = camera_connection_state(camera.status, last_heartbeat)
        get_latest_event: Callable[[str], Awaitable[CrystalCameraEvent | None]] | None = getattr(
            self.repo, "get_latest_event", None
        )
        latest_event = await get_latest_event(camera.id) if callable(get_latest_event) else None
        latest_result = (
            RuntimeEventResult.model_validate(latest_event.result_json)
            if latest_event is not None
            else None
        )
        preview_matches_result = bool(
            latest_event is not None
            and camera.preview_updated_at is not None
            and _as_utc(latest_event.acquired_at) == _as_utc(camera.preview_updated_at)
        )
        return CameraHealthResponse(
            camera_id=camera.id,
            status=connection_status,
            last_heartbeat_at=last_heartbeat,
            metrics=metrics,
            stale=stale,
            latest_frame_number=latest_event.frame_number if latest_event is not None else None,
            latest_result=latest_result,
            preview_matches_result=preview_matches_result,
        )

    async def _discard_unreferenced_preview(self, key: str | None) -> None:
        if key is None:
            return
        referenced = await self.db.scalar(
            select(CrystalInspection.id)
            .where(
                CrystalInspection.workspace_id == CRYSTAL_WORKSPACE_ID,
                CrystalInspection.image_storage_key == key,
                CrystalInspection.evidence_deleted_at.is_(None),
            )
            .limit(1)
        )
        if referenced is None:
            await _storage_delete(self.storage, key)

    async def get_preview(self, camera: CrystalCamera) -> bytes:
        if not camera.preview_storage_key:
            raise HTTPException(status_code=404, detail="Camera preview is not available.")
        return await _storage_get(self.storage, camera.preview_storage_key)

    async def store_live_preview(
        self,
        camera_id: str,
        content: bytes,
        frame_number: int,
        *,
        user_id: str,
        session_id: str,
    ) -> bool:
        """Persist a sampled browser-driven frame without creating inspection results."""
        await authorize_crystal_operator(self.db, user_id)
        camera = await self.repo.get_by_id(camera_id)
        if camera is None or camera.status == CameraStatus.INACTIVE.value:
            return False
        now = datetime.now(UTC)
        key = f"crystal/camera-previews/{camera.id}/{uuid4()}.jpg"
        await _storage_put(self.storage, key, content, content_type="image/jpeg")
        old_key = camera.preview_storage_key
        camera.preview_storage_key = key
        camera.preview_checksum = hashlib.sha256(content).hexdigest()
        camera.preview_content_type = "image/jpeg"
        camera.preview_updated_at = now
        camera.updated_at = now

        heartbeat = camera.last_heartbeat_at
        heartbeat_fresh = heartbeat is not None and _as_utc(heartbeat) >= now - timedelta(
            seconds=settings.CRYSTAL_CAMERA_HEALTH_STALE_SECONDS
        )
        previous = dict(camera.health_json or {})
        preview_owned = previous.get("preview_session_id") == session_id
        preview_reconnected = previous.get("provider") == "preview" and (
            frame_number == 1
            or camera.status != CameraStatus.ACTIVE.value
            or previous.get("status") != "running"
        )
        if not heartbeat_fresh or preview_owned or preview_reconnected:
            started_at = now
            if preview_owned and isinstance(previous.get("preview_started_at"), str):
                with contextlib.suppress(ValueError):
                    started_at = _as_utc(datetime.fromisoformat(previous["preview_started_at"]))
            elapsed = max((now - started_at).total_seconds(), 0.001)
            previous.update(
                {
                    "status": "running",
                    "provider": "preview",
                    "preview_session_id": session_id,
                    "preview_started_at": started_at.isoformat(),
                    "frames_acquired": max(
                        frame_number, _health_count(previous.get("frames_acquired"))
                    ),
                    "frames_inferred": _health_count(previous.get("frames_inferred")),
                    "frames_dropped": _health_count(previous.get("frames_dropped")),
                    "missed_triggers": _health_count(previous.get("missed_triggers")),
                    "trigger_timeouts": _health_count(previous.get("trigger_timeouts")),
                    "fps": min(1000.0, max(0, frame_number - 1) / elapsed),
                    "last_frame_at": now.isoformat(),
                    "last_error": None,
                }
            )
            camera.health_json = previous
            camera.status = CameraStatus.ACTIVE.value
            camera.last_heartbeat_at = now
        try:
            await self.db.flush()
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            await _storage_delete(self.storage, key)
            raise
        if old_key != key:
            await self._discard_unreferenced_preview(old_key)
        return True

    async def stop_live_preview(self, camera_id: str, *, user_id: str, session_id: str) -> None:
        """Stop health owned by this browser preview without touching other runtimes."""
        await authorize_crystal_operator(self.db, user_id)
        camera = await self.repo.get_by_id(camera_id)
        if (
            camera is None
            or camera.status == CameraStatus.INACTIVE.value
            or (camera.health_json or {}).get("preview_session_id") != session_id
        ):
            return
        now = datetime.now(UTC)
        health = dict(camera.health_json or {})
        health["status"] = "stopped"
        health["fps"] = 0.0
        camera.health_json = health
        camera.status = CameraStatus.OFFLINE.value
        camera.last_heartbeat_at = now
        camera.updated_at = now
        await self.db.commit()

    async def _load_explicit_event_context(
        self, _camera: CrystalCamera, event: RuntimeEventRequest, inspection: Any
    ) -> _EventContext:
        context = _EventContext()
        model_id = event.model_version_id or (
            inspection.model_version_id if inspection is not None else None
        )
        if model_id is not None:
            loaded_model = await self._load_model(model_id, required=True)
            if loaded_model is None:
                raise HTTPException(status_code=409, detail="Model version is unavailable.")
            context.model_version, context.model = loaded_model
        if event.recipe_version_id is not None:
            loaded_recipe = await self._load_recipe(event.recipe_version_id, required=True)
            if loaded_recipe is None:
                raise HTTPException(status_code=409, detail="Recipe version is unavailable.")
            context.recipe_version, context.recipe = loaded_recipe
            await validate_camera_recipe(self.db, context.recipe_version, _camera)
        return context

    async def _fill_active_event_context(
        self, camera: CrystalCamera, inspection: Any, context: _EventContext
    ) -> None:
        if inspection is not None or (
            context.model_version is not None and context.recipe_version is not None
        ):
            return
        active = await self._active_recipe(camera, required=False)
        if active is None:
            return
        context.deployment = active.deployment
        context.recipe_version = context.recipe_version or active.recipe_version
        context.recipe = context.recipe or active.recipe
        context.model_version = context.model_version or active.model_version
        context.model = context.model or active.model

    async def _find_missing_event_model(
        self, camera: CrystalCamera, event: RuntimeEventRequest, context: _EventContext
    ) -> None:
        if context.model_version is not None:
            return
        loaded = await self._find_model_by_result(camera, event)
        if loaded is not None:
            context.model_version, context.model = loaded

    @staticmethod
    def _validate_event_context(
        _camera: CrystalCamera,
        event: RuntimeEventRequest,
        inspection: Any,
        context: _EventContext,
    ) -> None:
        model_version = context.model_version
        recipe_version = context.recipe_version
        if model_version is not None:
            if event.result.model_id not in {model_version.id, model_version.model_id}:
                raise HTTPException(status_code=409, detail="Runtime model identity mismatch.")
            if event.result.model_version != model_version.version:
                raise HTTPException(status_code=409, detail="Runtime model version mismatch.")
        if (
            recipe_version is not None
            and model_version is not None
            and recipe_version.model_version_id != model_version.id
        ):
            raise HTTPException(status_code=409, detail="Recipe and model identities do not match.")
        if inspection is None:
            return
        if model_version is None or inspection.model_version_id != model_version.id:
            raise HTTPException(status_code=409, detail="Inspection model identity mismatch.")
        if (
            event.recipe_version_id is not None
            and inspection.recipe_version_id is not None
            and (recipe_version is None or inspection.recipe_version_id != recipe_version.id)
        ):
            raise HTTPException(status_code=409, detail="Inspection recipe identity mismatch.")

    async def _event_context(
        self,
        camera: CrystalCamera,
        event: RuntimeEventRequest,
        inspection: Any,
    ) -> tuple[Any, Any, Any, Any, Any]:
        if inspection is None:
            active = await self._active_recipe(camera, required=True)
            if active is None:
                raise HTTPException(status_code=409, detail="Camera has no active deployment.")
            if event.model_version_id not in {
                None,
                active.model_version.id,
            } or event.recipe_version_id not in {None, active.recipe_version.id}:
                raise HTTPException(
                    status_code=403, detail="Event does not match the camera's active deployment."
                )
            context = _EventContext(
                model_version=active.model_version,
                model=active.model,
                recipe_version=active.recipe_version,
                recipe=active.recipe,
                deployment=active.deployment,
            )
        else:
            context = await self._load_explicit_event_context(camera, event, inspection)
        await self._fill_active_event_context(camera, inspection, context)
        await self._find_missing_event_model(camera, event, context)
        self._validate_event_context(camera, event, inspection, context)
        return (
            context.model_version,
            context.model,
            context.recipe_version,
            context.recipe,
            context.deployment,
        )

    async def _load_event_inspection(
        self, camera: CrystalCamera, event: RuntimeEventRequest
    ) -> Any:
        if event.inspection_id is None:
            return None
        inspection = await self.inspection_repo.get_for_station(
            event.inspection_id, camera.station_id
        )
        if inspection is None:
            raise HTTPException(status_code=404, detail="Inspection not found.")
        owner = (inspection.runtime_metadata_json or {}).get("camera_id")
        if inspection.station_id != camera.station_id or (owner is not None and owner != camera.id):
            raise HTTPException(
                status_code=403, detail="Inspection does not belong to this camera station."
            )
        if inspection.execution_status in {
            ExecutionStatus.COMPLETED.value,
            ExecutionStatus.FAILED.value,
        }:
            raise HTTPException(status_code=409, detail="Inspection already has a terminal result.")
        if inspection.execution_status != ExecutionStatus.QUEUED.value:
            raise HTTPException(
                status_code=409, detail="Inspection was already claimed for execution."
            )
        return inspection

    @staticmethod
    def _update_camera_for_event(
        camera: CrystalCamera,
        event: RuntimeEventRequest,
        *,
        preview_key: str | None,
        preview_content: bytes | None,
        now: datetime,
    ) -> None:
        captured = _as_utc(event.acquired_at)
        camera.health_json = event.health.model_dump(mode="json")
        fresh = camera.preview_updated_at is None or captured >= _as_utc(camera.preview_updated_at)
        if preview_key is not None and preview_content is not None and fresh:
            camera.preview_storage_key = preview_key
            camera.preview_checksum = hashlib.sha256(preview_content).hexdigest()
            camera.preview_content_type = "image/jpeg"
            camera.preview_updated_at = captured
        camera.updated_at = now

    @staticmethod
    def _camera_event_entity(
        camera: CrystalCamera,
        event: RuntimeEventRequest,
        inspection: Any,
        payload_hash: str,
    ) -> CrystalCameraEvent:
        return CrystalCameraEvent(
            camera_id=camera.id,
            event_id=event.event_id,
            inspection_id=inspection.id if inspection is not None else None,
            payload_hash=payload_hash,
            frame_number=event.frame_number,
            acquired_at=_as_utc(event.acquired_at),
            result_json=event.result.model_dump(mode="json"),
            health_json=event.health.model_dump(mode="json"),
        )

    async def _create_runtime_inspection(  # noqa: PLR0913
        self,
        camera: CrystalCamera,
        event: RuntimeEventRequest,
        *,
        model_version: Any,
        recipe_version: Any,
        deployment: Any,
        preview_key: str,
        preview_content: bytes,
    ) -> Any:
        acquired_at = _as_utc(event.acquired_at)
        entity = await self.inspection_repo.create(
            model_version_id=model_version.id,
            station_id=camera.station_id,
            recipe_version_id=recipe_version.id if recipe_version is not None else None,
            deployment_id=deployment.id if deployment is not None else None,
            idempotency_key=hashlib.sha256(f"{camera.id}:{event.event_id}".encode()).hexdigest(),
            image_storage_key=preview_key,
            image_checksum=hashlib.sha256(preview_content).hexdigest(),
            original_filename=f"camera-{camera.id}-frame-{event.frame_number}.jpg",
            image_content_type="image/jpeg",
            image_size_bytes=len(preview_content),
            rules_json=list(recipe_version.rules_json or []) if recipe_version else [],
            runtime_metadata_json={"camera_id": camera.id, "event_id": event.event_id},
            model_storage_key=model_version.storage_key,
            model_checksum=model_version.checksum,
            created_by_id=camera.created_by_id,
        )
        entity.execution_status = ExecutionStatus.RUNNING.value
        entity.attempt_count = 1
        entity.started_at = acquired_at
        await self.db.flush()
        return entity

    async def _save_runtime_result(
        self,
        inspection: Any,
        event: RuntimeEventRequest,
        *,
        model_version: Any = None,
        recipe_version: Any = None,
    ) -> None:
        stage_manifest = None
        stored_stages = (
            getattr(recipe_version, "stages_json", None) or [] if recipe_version is not None else []
        )
        if recipe_version is None and getattr(inspection, "recipe_version_id", None):
            raise HTTPException(
                status_code=409, detail="The inspection recipe context is unavailable."
            )
        if stored_stages and model_version is None:
            raise HTTPException(
                status_code=409, detail="The stage manifest model context is unavailable."
            )
        if model_version is not None and recipe_version is not None:
            stage_manifest = await build_recipe_stage_manifest(
                self.db,
                recipe_version=recipe_version,
                primary_version=model_version,
                inspection=inspection,
                runtime_metadata={"allow_test_artifacts": settings.CRYSTAL_ALLOW_MOCK_INFERENCE},
            )
            if stored_stages and stage_manifest is None:
                raise HTTPException(
                    status_code=409, detail="The admitted stage manifest could not be built."
                )
        values = _result_values(event)
        decision = values["decision"]
        if decision != InspectionDecision.ERROR:
            evaluation = event.result.rule_evaluation
            expected = [rule["rule_type"] for rule in inspection.rules_json or []]
            actual = [rule.rule_type for rule in evaluation.results] if evaluation else []
            if expected != actual:
                raise HTTPException(
                    status_code=409,
                    detail="Runtime rule outcomes do not match the inspection recipe.",
                )
        await self.inspection_repo.save_result(
            inspection=inspection,
            decision=decision.value,
            detections_json=values["detections_json"],
            rule_results_json=values["rule_results_json"],
            inference_latency_ms=values["inference_latency_ms"],
            end_to_end_latency_ms=values["end_to_end_latency_ms"],
            stage_results_json=values["stage_results_json"],
            lineage_json=values["lineage_json"],
            stage_manifest=stage_manifest,
        )
        if decision == InspectionDecision.ERROR:
            await self.inspection_repo.mark_failed(
                inspection,
                error_code="RUNTIME_EXECUTION_ERROR",
                error_message=values["error_message"] or "Runtime execution failed.",
                inference_ms=values["inference_latency_ms"],
                total_ms=values["end_to_end_latency_ms"],
            )
        else:
            await self.inspection_repo.mark_completed(
                inspection,
                decision=decision.value,
                inference_ms=values["inference_latency_ms"],
                total_ms=values["end_to_end_latency_ms"],
                error_code=None,
                error_message=None,
            )

    @staticmethod
    def _duplicate_event_response(existing: Any, payload_hash: str) -> RuntimeEventResponse | None:
        if existing is None:
            return None
        if not hmac.compare_digest(existing.payload_hash, payload_hash):
            raise HTTPException(
                status_code=409, detail="Runtime event id was reused with a different payload."
            )
        return RuntimeEventResponse(status="duplicate", inspection_id=existing.inspection_id)

    def _decode_event_preview(self, event: RuntimeEventRequest) -> bytes | None:
        if event.preview_base64 is None:
            return None
        return decode_preview(
            event.preview_base64,
            max_bytes=getattr(settings, "CRYSTAL_CAMERA_PREVIEW_MAX_BYTES", MAX_PREVIEW_BYTES),
        )

    async def _prepare_event_inspection(
        self,
        camera: CrystalCamera,
        event: RuntimeEventRequest,
        preview_content: bytes | None,
    ) -> tuple[Any, Any, Any, Any]:
        inspection = await self._load_event_inspection(camera, event)
        model_version, _model, recipe_version, _recipe, deployment = await self._event_context(
            camera, event, inspection
        )
        if inspection is None and preview_content is None:
            raise HTTPException(
                status_code=409,
                detail="A preview is required to create a camera inspection.",
            )
        if inspection is None and model_version is None:
            raise HTTPException(
                status_code=409,
                detail="An approved model version could not be resolved for this inspection.",
            )
        if inspection is not None and preview_content is not None:
            preview_checksum = hashlib.sha256(preview_content).hexdigest()
            if preview_checksum != inspection.image_checksum:
                raise HTTPException(
                    status_code=409,
                    detail="Event preview does not match the inspection evidence checksum.",
                )
        return inspection, model_version, recipe_version, deployment

    async def _store_event_preview(
        self, camera: CrystalCamera, preview_content: bytes | None
    ) -> str | None:
        if preview_content is None:
            return None
        preview_key = f"crystal/camera-previews/{camera.id}/{uuid4()}.jpg"
        try:
            await _storage_put(
                self.storage, preview_key, preview_content, content_type="image/jpeg"
            )
        except Exception:
            await _storage_delete(self.storage, preview_key)
            raise
        return preview_key

    async def _discard_event_uploads(
        self, preview_key: str | None, evidence_key: str | None
    ) -> None:
        await _storage_delete(self.storage, preview_key)
        if evidence_key is not None:
            await discard_runtime_evidence(self.storage, evidence_key)

    async def _refresh_event_camera(
        self, camera_id: str, token_hash: str | None, station_id: str
    ) -> CrystalCamera:
        camera = await self.db.scalar(
            workspace_select(CrystalCamera)
            .where(CrystalCamera.id == camera_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if camera is None or camera.token_hash != token_hash:
            raise HTTPException(
                status_code=401, detail="Runtime identity changed during ingestion."
            )
        if camera.status == CameraStatus.INACTIVE.value or camera.station_id != station_id:
            raise HTTPException(
                status_code=409, detail="Camera assignment changed during ingestion."
            )
        return camera

    async def _finish_preview(
        self, camera: CrystalCamera, new_key: str | None, old_key: str | None
    ) -> None:
        if new_key is None:
            return
        obsolete = old_key if camera.preview_storage_key == new_key else new_key
        if obsolete != camera.preview_storage_key:
            await self._discard_unreferenced_preview(obsolete)

    async def ingest_event(
        self, camera: CrystalCamera, event: RuntimeEventRequest
    ) -> RuntimeEventResponse:
        camera_id, token_hash, station_id = camera.id, camera.token_hash, camera.station_id
        payload_hash = event_payload_hash(event)
        existing = await self.repo.get_event(camera_id, event.event_id, for_update=True)
        duplicate = self._duplicate_event_response(existing, payload_hash)
        if duplicate is not None:
            _observe_camera_health(camera, dict(camera.health_json or {}), event_status="duplicate")
            return duplicate

        preview_content = self._decode_event_preview(event)
        preview_key = None
        evidence_key = None
        old_preview_key = None
        try:
            (
                inspection,
                model_version,
                recipe_version,
                deployment,
            ) = await self._prepare_event_inspection(camera, event, preview_content)
            preview_key = await self._store_event_preview(camera, preview_content)
            if (
                inspection is None
                and preview_content is not None
                and evidence_key is not None
                and model_version is not None
            ):
                evidence_key = await store_runtime_evidence(self.storage, preview_content)
            # Do not hold the event's camera foreign-key lock during storage I/O.
            # The unique constraint still serializes competing event identities.
            event_entity = self._camera_event_entity(camera, event, None, payload_hash)
            self.db.add(event_entity)
            await self.db.flush()
            if (
                inspection is None
                and preview_content is not None
                and evidence_key is not None
                and model_version is not None
            ):
                inspection = await self._create_runtime_inspection(
                    camera,
                    event,
                    model_version=model_version,
                    recipe_version=recipe_version,
                    deployment=deployment,
                    preview_key=evidence_key,
                    preview_content=preview_content,
                )
            if inspection is not None:
                await self._save_runtime_result(
                    inspection,
                    event,
                    model_version=model_version,
                    recipe_version=recipe_version,
                )

            camera = await self._refresh_event_camera(camera_id, token_hash, station_id)
            old_preview_key = camera.preview_storage_key
            previous_metrics = dict(camera.health_json or {})
            now = datetime.now(UTC)
            self._update_camera_for_event(
                camera,
                event,
                preview_key=preview_key,
                preview_content=preview_content,
                now=now,
            )
            event_entity.inspection_id = inspection.id if inspection is not None else None
            await self._persist_tracking_events(camera, event, event_entity)
            await self.db.flush()
            await self.db.commit()
            if inspection is not None:
                _observe_camera_execution_metrics(inspection, event)
            _observe_camera_health(camera, previous_metrics, event_status="accepted")
        except IntegrityError as exc:
            await self.db.rollback()
            await self._discard_event_uploads(preview_key, evidence_key)
            existing = await self.repo.get_event(camera_id, event.event_id)
            if existing is not None and hmac.compare_digest(existing.payload_hash, payload_hash):
                return RuntimeEventResponse(
                    status="duplicate", inspection_id=existing.inspection_id
                )
            raise HTTPException(
                status_code=409, detail="Runtime event could not be persisted."
            ) from exc
        except Exception:
            await self.db.rollback()
            await self._discard_event_uploads(preview_key, evidence_key)
            raise

        await self._finish_preview(camera, preview_key, old_preview_key)
        return RuntimeEventResponse(
            status="accepted", inspection_id=inspection.id if inspection is not None else None
        )

    async def _persist_tracking_events(
        self,
        camera: CrystalCamera,
        event: RuntimeEventRequest,
        camera_event: CrystalCameraEvent,
    ) -> None:
        """Persist zone events in the same transaction as their camera envelope."""
        for tracking_event in event.result.tracking_events:
            prefix = f"{camera.id}:{tracking_event.session_id}:"
            if (
                tracking_event.camera_id != camera.id
                or tracking_event.session_id != event.result.tracking_session_id
                or not tracking_event.track_id.startswith(prefix)
            ):
                raise HTTPException(
                    status_code=409, detail="Runtime tracking identity does not match the camera."
                )
            if (
                abs(
                    (
                        _as_utc(tracking_event.occurred_at) - _as_utc(event.acquired_at)
                    ).total_seconds()
                )
                > 1
            ):
                raise HTTPException(
                    status_code=409, detail="Tracking event timestamp does not match its frame."
                )
            payload = tracking_event.model_dump(mode="json")
            existing = await self.db.scalar(
                select(CrystalTrackingEvent).where(
                    CrystalTrackingEvent.camera_id == camera.id,
                    CrystalTrackingEvent.event_key == tracking_event.event_id,
                )
            )
            if existing is not None:
                if existing.payload_json != payload:
                    raise HTTPException(
                        status_code=409, detail="Tracking event identity has a different payload."
                    )
                continue

            entity = CrystalTrackingEvent(
                camera_id=camera.id,
                camera_event_id=camera_event.id,
                station_id=camera.station_id,
                event_key=tracking_event.event_id,
                track_id=tracking_event.track_id,
                session_id=tracking_event.session_id,
                zone_id=tracking_event.zone_id,
                zone_name=tracking_event.zone_name,
                event_type=tracking_event.event_type,
                direction=tracking_event.direction,
                occurred_at=_as_utc(tracking_event.occurred_at),
                x=tracking_event.x,
                y=tracking_event.y,
                dwell_seconds=tracking_event.dwell_seconds,
                payload_json=payload,
            )
            try:
                async with self.db.begin_nested():
                    self.db.add(entity)
                    await self.db.flush()
            except IntegrityError:
                existing = await self.db.scalar(
                    select(CrystalTrackingEvent).where(
                        CrystalTrackingEvent.camera_id == camera.id,
                        CrystalTrackingEvent.event_key == tracking_event.event_id,
                    )
                )
                if existing is None or existing.payload_json != payload:
                    raise
