"""Fail-closed checks for immutable recipe snapshots and their dependencies."""

import hmac
import re
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.crystal.calibration import service as calibration_service
from backend.modules.crystal.calibration.models import CrystalCalibration
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.model_registry.models import (
    CrystalModelVersion,
    ModelVersionStatus,
)
from backend.modules.crystal.model_registry.schemas import (
    ModelInferenceMetadata,
    parse_model_inference_metadata,
)
from backend.modules.crystal.recipes.checksum import (
    CHECKSUM_FORMAT_VERSION,
    recipe_version_checksum,
)
from backend.modules.crystal.recipes.models import CrystalRecipe, CrystalRecipeVersion, RecipeStatus
from backend.modules.crystal.recipes.schemas import (
    validate_available_stages,
    validate_recipe_runtime_policy,
)
from backend.modules.crystal.repository import workspace_get, workspace_select
from backend.modules.crystal.stations.models import CrystalStation

_CHECKSUM = re.compile(r"^[0-9a-f]{64}$")
_STAGE_TASK = {"anomaly": "anomaly", "segmentation": "segmentation"}
_SUPPORTED_ENGINES = frozenset({"anomaly", "segmentation", "measurement", "ocr"})
_RUNTIME_ENGINE_BY_STAGE = {
    "anomaly": "onnx",
    "segmentation": "onnx",
    "measurement": "measurement",
    "ocr": "ocr",
}


def _reject(message: str) -> NoReturn:
    raise HTTPException(status_code=409, detail=message)


def _check_runtime_policy(version: CrystalRecipeVersion) -> None:
    try:
        validate_recipe_runtime_policy(
            regions=getattr(version, "regions_of_interest_json", None) or [],
            timeout_settings=getattr(version, "timeout_settings_json", None) or {},
            evidence_retention=getattr(version, "evidence_retention_json", None) or {},
        )
    except ValueError as exc:
        _reject(str(exc))


def _recipe_checksum(version: CrystalRecipeVersion) -> str:
    stored = getattr(version, "checksum", None)
    checksum_version = getattr(version, "checksum_version", 1)
    if checksum_version in {None, 0, 1}:
        return str(stored or "")
    if checksum_version != CHECKSUM_FORMAT_VERSION:
        _reject("Recipe checksum format version is not supported.")
    return recipe_version_checksum(
        model_version_id=version.model_version_id,
        preprocessing=getattr(version, "preprocessing_json", None) or {},
        regions=getattr(version, "regions_of_interest_json", None) or [],
        rules=getattr(version, "rules_json", None) or [],
        timeout=getattr(version, "timeout_settings_json", None) or {},
        evidence=getattr(version, "evidence_retention_json", None) or {},
        stages=getattr(version, "stages_json", None) or [],
    )


def _validate_recipe_identity(
    version: CrystalRecipeVersion, *, enforce_runtime_policy: bool
) -> None:
    if enforce_runtime_policy:
        _check_runtime_policy(version)
    try:
        expected_checksum = _recipe_checksum(version)
    except (TypeError, ValueError, ValidationError):
        _reject("Recipe version checksum cannot be validated; recipe content is invalid.")
    if not hmac.compare_digest(
        str(getattr(version, "checksum", "") or ""),
        expected_checksum,
    ):
        _reject("Recipe version content no longer matches its immutable checksum.")


async def _load_model_version(
    db: AsyncSession, version_id: str, *, lock: bool
) -> CrystalModelVersion | None:
    statement = (
        workspace_select(CrystalModelVersion)
        .where(CrystalModelVersion.id == version_id)
        .execution_options(populate_existing=True)
    )
    if lock:
        statement = statement.with_for_update()
    return await db.scalar(statement)


async def _validate_calibration(
    db: AsyncSession,
    reference: dict[str, Any],
    *,
    station_id: str | None,
    camera_id: str | None,
    lock: bool,
) -> None:
    calibration_id = reference.get("calibration_version_id") or reference.get("id")
    if not calibration_id:
        _reject("Measurement stages require a registered calibration version.")
    statement = (
        workspace_select(CrystalCalibration)
        .where(CrystalCalibration.id == calibration_id)
        .execution_options(populate_existing=True)
    )
    if lock:
        statement = statement.with_for_update()
    record = await db.scalar(statement)
    if record is None:
        _reject("Calibration version is unavailable.")
    # The service verifies approval and recomputes the digest from server-owned content.
    record = await calibration_service.get_approved_calibration_record(
        db, calibration_id=calibration_id
    )
    supplied_checksum = reference.get("calibration_checksum", reference.get("checksum"))
    if supplied_checksum is not None and not hmac.compare_digest(
        supplied_checksum, record.checksum
    ):
        _reject("Calibration checksum does not match the approved record.")
    if station_id is not None and record.station_id != station_id:
        _reject("Calibration station does not match the deployment station.")
    if camera_id is not None and record.camera_id not in {None, camera_id}:
        _reject("Calibration camera does not match the runtime camera.")
    if reference.get("station_id") not in {None, record.station_id}:
        _reject("Calibration reference station does not match its approved record.")
    if reference.get("camera_id") not in {None, record.camera_id}:
        _reject("Calibration reference camera does not match its approved record.")
    if reference.get("lens_id") not in {None, record.lens_id}:
        _reject("Calibration reference lens does not match its approved record.")


async def _approved_model_metadata(
    model_version: CrystalModelVersion, *, label: str
) -> dict[str, Any]:
    if model_version.status != ModelVersionStatus.APPROVED.value:
        _reject(f"{label} is not approved.")
    if not _CHECKSUM.fullmatch(model_version.checksum or ""):
        _reject(f"{label} checksum is invalid.")
    if model_version.validation_error:
        _reject(f"{label} has no successful validation evidence.")
    raw_metadata = dict(model_version.metadata_json or {})
    test_only = bool(raw_metadata.pop("test_only", False))
    if test_only and not settings.CRYSTAL_ALLOW_MOCK_INFERENCE:
        _reject(f"Test-only {label.lower()} is disabled for deployment.")
    try:
        return parse_model_inference_metadata(
            raw_metadata,
            allow_mock=settings.CRYSTAL_ALLOW_MOCK_INFERENCE,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{label} task metadata is not validated.",
        ) from exc


async def _validate_stage_artifact(db: AsyncSession, stage: dict[str, Any], *, lock: bool) -> None:
    provider = stage["provider"]
    reference = stage["artifacts"][0]
    artifact = await _load_model_version(db, reference["model_version_id"], lock=lock)
    if artifact is None:
        _reject("Stage artifact is unavailable.")
    metadata = await _approved_model_metadata(artifact, label="Stage artifact")
    if not hmac.compare_digest(reference["checksum"], artifact.checksum):
        _reject("Stage artifact checksum does not match its approved record.")
    if reference.get("model_version") not in {None, artifact.version}:
        _reject("Stage artifact version does not match its approved record.")
    if metadata.get("task") != provider:
        _reject("Stage artifact task does not match its provider.")
    raw_metadata = dict(artifact.metadata_json or {})
    raw_metadata.pop("test_only", None)
    try:
        stage_signature = dict(stage["signature"])
        stage_signature.pop("task", None)
        expected = ModelInferenceMetadata.model_validate(
            {"task": provider, "signature": stage_signature}
        ).signature
        stored = ModelInferenceMetadata.model_validate(raw_metadata).signature
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Stage signature is not validated.") from exc
    if expected is None or stored is None or expected.model_dump() != stored.model_dump():
        _reject("Stage signature does not match the artifact validation evidence.")


async def _validate_worker_engine_availability(
    db: AsyncSession,
    *,
    required_engines: set[str],
    station_id: str,
    camera_id: str | None,
    lock: bool,
) -> None:
    if not required_engines:
        return
    statement = workspace_select(CrystalCamera).where(CrystalCamera.station_id == station_id)
    if camera_id is not None:
        statement = statement.where(CrystalCamera.id == camera_id)
    if lock:
        statement = statement.with_for_update()
    cameras = list((await db.execute(statement)).scalars().all())
    stale_after = timedelta(seconds=getattr(settings, "CRYSTAL_CAMERA_HEALTH_STALE_SECONDS", 120))
    now = datetime.now(UTC)
    for camera in cameras:
        heartbeat_at = camera.last_heartbeat_at
        if heartbeat_at is None:
            continue
        if heartbeat_at.tzinfo is None:
            heartbeat_at = heartbeat_at.replace(tzinfo=UTC)
        if now - heartbeat_at.astimezone(UTC) > stale_after:
            continue
        capabilities = (camera.health_json or {}).get("engine_capabilities", {})
        if all(
            isinstance(capability := capabilities.get(name), dict)
            and capability.get("name") == name
            and capability.get("available") is True
            and capability.get("version")
            for name in required_engines
        ):
            return
    required = ", ".join(sorted(required_engines))
    target = f"camera '{camera_id}'" if camera_id is not None else f"station '{station_id}'"
    _reject(f"No fresh runtime at {target} reports required recipe engines: {required}.")


async def validate_recipe_eligibility(
    db: AsyncSession,
    version: CrystalRecipeVersion,
    *,
    station_id: str | None = None,
    camera_id: str | None = None,
    lock: bool = False,
    enforce_runtime_policy: bool = True,
) -> None:
    """Check a recipe and all referenced records, optionally locking dependencies."""
    _validate_recipe_identity(version, enforce_runtime_policy=enforce_runtime_policy)

    try:
        stages = validate_available_stages(version.stages_json or [])
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"Recipe stages are invalid: {exc}") from exc

    model_version = await _load_model_version(db, version.model_version_id, lock=lock)
    if model_version is None:
        _reject("Recipe requires an approved model version.")
    metadata = await _approved_model_metadata(model_version, label="Model artifact")

    if metadata.get("task", "object_detection") != "object_detection":
        _reject("The primary model must be an approved object detection model.")
    if metadata.get("provider", "onnx") == "mock" and not settings.CRYSTAL_ALLOW_MOCK_INFERENCE:
        _reject("Test-only model artifacts are disabled for deployment.")

    required_engines: set[str] = set()
    for stage in stages:
        provider = stage["provider"]
        if provider not in _SUPPORTED_ENGINES:
            _reject("Recipe stage engine is not available to workers.")
        required_engines.add(_RUNTIME_ENGINE_BY_STAGE[provider])
        if provider in _STAGE_TASK:
            await _validate_stage_artifact(db, stage, lock=lock)
        elif provider == "measurement":
            await _validate_calibration(
                db,
                stage.get("calibration") or {},
                station_id=station_id,
                camera_id=camera_id,
                lock=lock,
            )
    if station_id is not None and (camera_id is not None or lock):
        await _validate_worker_engine_availability(
            db,
            required_engines=required_engines,
            station_id=station_id,
            camera_id=camera_id,
            lock=lock,
        )


async def validate_camera_recipe(
    db: AsyncSession, version: CrystalRecipeVersion, camera: CrystalCamera
) -> None:
    """Recheck a delivered recipe against its concrete station and camera."""
    recipe = await workspace_get(db, CrystalRecipe, version.recipe_id)
    if recipe is None or recipe.status == RecipeStatus.ARCHIVED.value:
        _reject("Camera recipe is archived or unavailable.")
    station = await workspace_get(db, CrystalStation, camera.station_id)
    if station is None:
        _reject("Camera station is unavailable.")
    await validate_recipe_eligibility(db, version, station_id=station.id, camera_id=camera.id)
