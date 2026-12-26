"""Build bounded one-shot stage manifests from approved backend records."""

import copy
import hashlib
from collections.abc import Awaitable, Callable
from typing import Any

from backend.modules.crystal.calibration import service as calibration_service
from backend.modules.crystal.inspections.runtime import RuntimeContractError
from backend.modules.crystal.model_registry import repository as registry_repository
from backend.modules.crystal.model_registry.models import ModelVersionStatus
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


def _validate_manifest(manifest: dict[str, Any]) -> None:
    stages = manifest.get("stages")
    if not isinstance(stages, list) or not 1 <= len(stages) <= MAX_STAGE_COUNT:
        raise _error("STAGE_MANIFEST_INVALID", "A stage manifest requires 1 to 20 stages.")
    for stage in stages:
        if not isinstance(stage, dict):
            raise _error("STAGE_MANIFEST_INVALID", "Stage entries must be objects.")
        provider = stage.get("provider")
        artifacts = _artifacts(stage)
        if provider in {"anomaly", "segmentation"}:
            if len(artifacts) != 1 or not isinstance(stage.get("signature"), dict):
                raise _error(
                    "STAGE_MANIFEST_INVALID",
                    f"{provider} requires one artifact and an explicit signature.",
                )
        elif provider == "measurement":
            if (
                artifacts
                or not isinstance(stage.get("calibration"), dict)
                or not stage.get("request")
            ):
                raise _error(
                    "STAGE_MANIFEST_INVALID",
                    "Measurement requires calibration and a request without model artifacts.",
                )
        elif provider == "ocr":
            if artifacts or stage.get("calibration") is not None:
                raise _error("STAGE_MANIFEST_INVALID", "OCR accepts only engine options.")
        else:
            raise _error("STAGE_MANIFEST_INVALID", "Unsupported advanced stage provider.")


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
    return recipe_version


async def _resolve_artifact(
    db: Any,
    artifact: dict[str, Any],
    *,
    storage_get: StorageGetter,
    runtime_metadata: dict[str, Any],
    stage_index: int,
    artifact_index: int,
) -> tuple[str, bytes]:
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
    content = await storage_get(version.storage_key)
    if hashlib.sha256(content).hexdigest() != version.checksum:
        raise _error("STAGE_ARTIFACT_CHECKSUM_MISMATCH", "Stored artifact checksum mismatch.")
    local_name = f"stage_{stage_index}_artifact_{artifact_index}.onnx"
    artifact["key"] = artifact.get("key", f"artifact_{artifact_index}")
    artifact["model_version"] = version.version
    artifact["checksum"] = version.checksum
    artifact["status"] = "approved"
    artifact["test_only"] = test_only
    artifact["local_name"] = local_name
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

    stages = copy.deepcopy(stored_stages)
    artifact_bytes: dict[str, bytes] = {}
    for stage_index, stage in enumerate(stages):
        if not isinstance(stage, dict):
            raise _error("STAGE_MANIFEST_INVALID", "Stage entries must be objects.")
        for artifact_index, artifact in enumerate(_artifacts(stage)):
            local_name, content = await _resolve_artifact(
                db,
                artifact,
                storage_get=storage_get,
                runtime_metadata=runtime_metadata,
                stage_index=stage_index,
                artifact_index=artifact_index,
            )
            artifact_bytes[local_name] = content
        if stage.get("calibration") is not None:
            stage["calibration"] = await _resolve_calibration(db, stage["calibration"])

    manifest = {
        "contract_version": "1.0",
        "recipe_version_id": recipe_version.id,
        "model_id": primary_version.model_id or primary_version.id,
        "model_version": primary_version.version,
        "model_version_id": primary_version.id,
        "model_checksum": primary_version.checksum,
        "stages": stages,
    }
    _validate_manifest(manifest)
    return manifest, artifact_bytes


__all__ = ["build_stage_execution"]
