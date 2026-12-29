"""Build bounded one-shot stage manifests from approved backend records."""

import copy
import hashlib
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException

from backend.modules.crystal.calibration import service as calibration_service
from backend.modules.crystal.inspections.runtime import RuntimeContractError
from backend.modules.crystal.model_registry import repository as registry_repository
from backend.modules.crystal.model_registry.models import ModelVersionStatus
from backend.modules.crystal.recipes.eligibility import validate_recipe_eligibility
from backend.modules.crystal.recipes.models import CrystalRecipeVersion, RecipeVersionStatus
from backend.modules.crystal.repository import workspace_get

StorageGetter = Callable[[str], Awaitable[bytes]]
MAX_STAGE_COUNT = 20


def _error(code: str, message: str) -> RuntimeContractError:
    return RuntimeContractError(code, message)


def _artifacts(stage: dict[str, Any]) -> list[dict[str, Any]]:
    values = stage.get("artifacts")
    if values is None and stage.get("artifact") is not None:
        values = [stage["artifact"]]
    return [value for value in values or [] if isinstance(value, dict)]


def _calibration_snapshot(record: Any) -> dict[str, Any]:
    return {
        "calibration_version_id": record.id,
        "version": record.version,
        "station_id": record.station_id,
        "camera_id": record.camera_id,
        "lens_id": record.lens_id,
        "geometry": record.geometry_json,
        "uncertainty": record.uncertainty_json,
        "status": record.status,
        "checksum": record.checksum,
        "notes": record.notes,
    }


_MANIFEST_FIELDS = {
    "anomaly": {"provider", "artifacts", "signature"},
    "segmentation": {"provider", "artifacts", "signature"},
    "measurement": {"provider", "calibration", "request"},
    "ocr": {"provider", "options"},
}
_MANIFEST_ARTIFACT_FIELDS = {
    "key",
    "model_version_id",
    "model_version",
    "checksum",
    "task",
    "storage_key",
    "status",
    "test_only",
    "local_name",
}


def _validate_model_manifest_stage(
    stage: dict[str, Any], provider: str, artifacts: list[dict[str, Any]]
) -> None:
    if len(artifacts) != 1 or not isinstance(stage.get("signature"), dict):
        raise _error(
            "STAGE_MANIFEST_INVALID",
            f"{provider} requires one artifact and an explicit signature.",
        )
    artifact = artifacts[0]
    if set(artifact) - _MANIFEST_ARTIFACT_FIELDS:
        raise _error("STAGE_MANIFEST_INVALID", f"{provider} has unsupported artifact fields.")
    if artifact.get("task") not in {None, provider}:
        raise _error("STAGE_MANIFEST_INVALID", f"{provider} artifact task conflicts.")
    if stage["signature"].get("task") not in {None, provider}:
        raise _error("STAGE_MANIFEST_INVALID", f"{provider} signature task conflicts.")


def _validate_manifest_stage(stage: Any) -> None:
    if not isinstance(stage, dict):
        raise _error("STAGE_MANIFEST_INVALID", "Stage entries must be objects.")
    provider = stage.get("provider")
    allowed = _MANIFEST_FIELDS.get(provider) if isinstance(provider, str) else None
    if allowed is None:
        raise _error("STAGE_MANIFEST_INVALID", "Unsupported advanced stage provider.")
    unsupported = set(stage) - allowed
    if unsupported:
        raise _error(
            "STAGE_MANIFEST_INVALID",
            f"{provider} does not support fields: {', '.join(sorted(unsupported))}.",
        )
    artifacts = _artifacts(stage)
    if provider in {"anomaly", "segmentation"}:
        _validate_model_manifest_stage(stage, provider, artifacts)
    elif provider == "measurement":
        if artifacts or not isinstance(stage.get("calibration"), dict) or not stage.get("request"):
            raise _error(
                "STAGE_MANIFEST_INVALID",
                "Measurement requires calibration and a request without model artifacts.",
            )
    elif artifacts or stage.get("calibration") is not None:
        raise _error("STAGE_MANIFEST_INVALID", "OCR accepts only engine options.")


def _validate_manifest(manifest: dict[str, Any]) -> None:
    stages = manifest.get("stages")
    if not isinstance(stages, list) or not 1 <= len(stages) <= MAX_STAGE_COUNT:
        raise _error("STAGE_MANIFEST_INVALID", "A stage manifest requires 1 to 20 stages.")
    for stage in stages:
        _validate_manifest_stage(stage)


async def _recipe_for_inspection(
    db: Any, inspection: Any, primary_version: Any
) -> CrystalRecipeVersion | None:
    recipe_version_id = getattr(inspection, "recipe_version_id", None)
    if not recipe_version_id:
        return None
    recipe_version = await workspace_get(db, CrystalRecipeVersion, recipe_version_id)
    if recipe_version is None:
        raise _error("RECIPE_VERSION_NOT_FOUND", "Recipe version not found.")
    if (
        getattr(recipe_version, "status", RecipeVersionStatus.PUBLISHED.value)
        != RecipeVersionStatus.PUBLISHED.value
    ):
        raise _error("RECIPE_NOT_PUBLISHED", "Inspection stages require a published recipe.")
    if recipe_version.model_version_id != primary_version.id:
        raise _error("RECIPE_MODEL_MISMATCH", "Recipe and inspection model versions differ.")
    runtime_metadata = getattr(inspection, "runtime_metadata_json", None) or {}
    if not isinstance(runtime_metadata, dict):
        raise _error("RECIPE_CAMERA_INVALID", "Inspection runtime metadata is invalid.")
    camera_id = runtime_metadata.get("camera_id")
    station_id = getattr(inspection, "station_id", None)
    if camera_id is not None and station_id is None:
        raise _error("RECIPE_CAMERA_INVALID", "Camera inspections require a station identity.")
    try:
        await validate_recipe_eligibility(
            db, recipe_version, station_id=station_id, camera_id=camera_id
        )
    except HTTPException as exc:
        raise _error("RECIPE_NOT_ELIGIBLE", "Recipe dependencies are no longer eligible.") from exc
    return recipe_version


async def _resolve_artifact(
    db: Any,
    artifact: dict[str, Any],
    *,
    storage_get: StorageGetter | None,
    runtime_metadata: dict[str, Any],
    stage_index: int,
    artifact_index: int,
) -> tuple[str | None, bytes | None]:
    version_id = artifact.get("model_version_id")
    if not version_id:
        raise _error("STAGE_ARTIFACT_INVALID", "Stage artifact has no model version ID.")
    version = await registry_repository.get_version(db, version_id)
    if version is None or version.status != ModelVersionStatus.APPROVED.value:
        raise _error("STAGE_ARTIFACT_NOT_APPROVED", "Stage artifact is not approved.")
    if artifact.get("checksum") != version.checksum:
        raise _error("STAGE_ARTIFACT_LINEAGE_MISMATCH", "Stage artifact checksum mismatch.")
    if artifact.get("model_version") not in {None, version.version}:
        raise _error("STAGE_ARTIFACT_LINEAGE_MISMATCH", "Stage artifact version mismatch.")
    metadata = getattr(version, "metadata_json", None) or {}
    test_only = bool(metadata.get("test_only", False))
    if test_only and not runtime_metadata.get("allow_test_artifacts"):
        raise _error("TEST_ARTIFACT_NOT_ALLOWED", "Test-only artifacts require explicit opt-in.")
    content: bytes | None = None
    local_name: str | None = None
    if storage_get is not None:
        content = await storage_get(version.storage_key)
        if hashlib.sha256(content).hexdigest() != version.checksum:
            raise _error("STAGE_ARTIFACT_CHECKSUM_MISMATCH", "Stored artifact checksum mismatch.")
        local_name = f"stage_{stage_index}_artifact_{artifact_index}.onnx"
        artifact["local_name"] = local_name
    artifact["key"] = artifact.get("key", f"artifact_{artifact_index}")
    artifact["model_version"] = version.version
    artifact["checksum"] = version.checksum
    artifact["status"] = "approved"
    artifact["test_only"] = test_only
    return local_name, content


async def _resolve_calibration(db: Any, calibration: Any) -> dict[str, Any]:
    if not isinstance(calibration, dict):
        raise _error("CALIBRATION_INVALID", "Calibration reference must be an object.")
    calibration_id = calibration.get("calibration_version_id") or calibration.get("id")
    if not calibration_id:
        raise _error("CALIBRATION_INVALID", "Calibration reference has no version ID.")
    record = await calibration_service.get_approved_calibration_record(
        db, calibration_id=calibration_id
    )
    if calibration.get("calibration_checksum", calibration.get("checksum")) not in {
        None,
        record.checksum,
    }:
        raise _error("CALIBRATION_LINEAGE_MISMATCH", "Calibration checksum mismatch.")
    return _calibration_snapshot(record)


async def _prepare_manifest_stages(
    db: Any,
    stored_stages: list[Any],
    *,
    storage_get: StorageGetter | None,
    runtime_metadata: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
    stages = copy.deepcopy(stored_stages)
    artifact_bytes: dict[str, bytes] = {}
    for stage_index, stage in enumerate(stages):
        if not isinstance(stage, dict):
            raise _error("STAGE_MANIFEST_INVALID", "Stage entries must be objects.")
        if "artifacts" not in stage and isinstance(stage.get("artifact"), dict):
            stage["artifacts"] = [stage.pop("artifact")]
        for artifact_index, artifact in enumerate(_artifacts(stage)):
            local_name, content = await _resolve_artifact(
                db,
                artifact,
                storage_get=storage_get,
                runtime_metadata=runtime_metadata,
                stage_index=stage_index,
                artifact_index=artifact_index,
            )
            if local_name is not None and content is not None:
                artifact_bytes[local_name] = content
        if stage.get("calibration") is not None:
            stage["calibration"] = await _resolve_calibration(db, stage["calibration"])
    return stages, artifact_bytes


def _recipe_transforms(recipe_version: CrystalRecipeVersion) -> list[dict[str, Any]]:
    preprocessing = getattr(recipe_version, "preprocessing_json", None) or {}
    if not preprocessing:
        return [{"kind": "identity", "reversible": True}]
    strategy = preprocessing.get("resize_strategy", preprocessing.get("resize", "stretch"))
    kind = {"crop": "crop", "letterbox": "letterbox"}.get(strategy, "resize")
    transform: dict[str, Any] = {"kind": kind, "reversible": True}
    for key in (
        "input_width",
        "input_height",
        "original_width",
        "original_height",
        "scale_x",
        "scale_y",
        "pad_x",
        "pad_y",
        "crop_x",
        "crop_y",
    ):
        if key in preprocessing:
            transform[key] = preprocessing[key]
    transform["strategy"] = strategy
    return [transform]


def _stage_manifest(
    recipe_version: CrystalRecipeVersion,
    primary_version: Any,
    stages: list[dict[str, Any]],
    *,
    inspection: Any = None,
) -> dict[str, Any]:
    recipe_checksum = getattr(recipe_version, "checksum", None)
    if not recipe_checksum:
        raise _error("RECIPE_CHECKSUM_MISSING", "Recipe version checksum is required.")
    return {
        "contract_version": "1.0",
        "recipe_version_id": recipe_version.id,
        "recipe_checksum": recipe_checksum,
        "model_id": getattr(primary_version, "model_id", None) or primary_version.id,
        "model_version": primary_version.version,
        "model_version_id": primary_version.id,
        "model_checksum": primary_version.checksum,
        "attempt_generation": getattr(inspection, "attempt_count", None),
        "transforms": _recipe_transforms(recipe_version),
        "stages": stages,
    }


async def build_stage_execution(
    db: Any,
    *,
    inspection: Any,
    primary_version: Any,
    storage_get: StorageGetter,
    runtime_metadata: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, bytes]] | None:
    """Resolve recipe stages into a one-shot manifest and bounded artifact map."""

    recipe_version = await _recipe_for_inspection(db, inspection, primary_version)
    if recipe_version is None:
        return None
    stored_stages = getattr(recipe_version, "stages_json", None) or []
    if not stored_stages:
        return None

    stages, artifact_bytes = await _prepare_manifest_stages(
        db,
        stored_stages,
        storage_get=storage_get,
        runtime_metadata=runtime_metadata,
    )
    manifest = _stage_manifest(recipe_version, primary_version, stages, inspection=inspection)
    _validate_manifest(manifest)
    return manifest, artifact_bytes


async def build_recipe_stage_manifest(
    db: Any,
    *,
    recipe_version: Any,
    primary_version: Any,
    inspection: Any = None,
    storage_get: StorageGetter | None = None,
    runtime_metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Build the admitted manifest for continuous camera ingestion."""

    if recipe_version is None or primary_version is None:
        return None
    stored_stages = getattr(recipe_version, "stages_json", None) or []
    if not stored_stages:
        return None
    stages, _ = await _prepare_manifest_stages(
        db,
        stored_stages,
        storage_get=storage_get,
        runtime_metadata=runtime_metadata or {},
    )
    manifest = _stage_manifest(recipe_version, primary_version, stages, inspection=inspection)
    _validate_manifest(manifest)
    return manifest


__all__ = ["build_recipe_stage_manifest", "build_stage_execution"]
