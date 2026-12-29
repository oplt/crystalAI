"""Backend one-shot stage manifest construction and service handoff."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.inspections import service as inspection_service_module
from backend.modules.crystal.inspections.models import ExecutionStatus
from backend.modules.crystal.inspections.runtime import (
    RuntimeContractError,
    RuntimeInferenceResponse,
)
from backend.modules.crystal.inspections.stages import build_stage_execution

ROOT = Path(__file__).resolve().parents[5]
A1 = ROOT / "services/crystal-runtime/tests/fixtures/anomaly_segmentation_v1"
A1_MANIFEST = json.loads((A1 / "manifest.json").read_text())


def _primary() -> SimpleNamespace:
    return SimpleNamespace(
        id="primary-version",
        model_id="model-1",
        version="v1",
        checksum="primary-checksum",
        storage_key="primary-key",
        metadata_json={},
    )


def _recipe(artifact: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id="recipe-version",
        model_version_id="primary-version",
        checksum="recipe-checksum",
        status="published",
        stages_json=[
            {
                "provider": "anomaly",
                "artifacts": [artifact],
                "signature": {
                    "input_name": "images",
                    "output_name": "score",
                    "input_shape": [1, 3, 8, 8],
                    "output_shape": [1, 1],
                },
            }
        ],
    )


@pytest.mark.asyncio
async def test_build_stage_execution_resolves_approved_artifacts(monkeypatch) -> None:
    entry = A1_MANIFEST["fixtures"][0]
    content = (A1 / entry["file"]).read_bytes()
    checksum = hashlib.sha256(content).hexdigest()
    artifact = {
        "model_version_id": "artifact-version",
        "model_version": entry["artifact"]["model_version"],
        "checksum": checksum,
    }
    version = SimpleNamespace(
        id="artifact-version",
        version=entry["artifact"]["model_version"],
        checksum=checksum,
        storage_key="artifact-key",
        status="approved",
        metadata_json={"test_only": True},
    )
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.stages.workspace_get",
        AsyncMock(return_value=_recipe(artifact)),
    )
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.stages.registry_repository.get_version",
        AsyncMock(return_value=version),
    )
    validate_eligibility = AsyncMock()
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.stages.validate_recipe_eligibility",
        validate_eligibility,
    )
    inspection = SimpleNamespace(
        recipe_version_id="recipe-version",
        station_id="station",
        runtime_metadata_json={"camera_id": "camera"},
    )

    async def storage_get(key):
        assert key == "artifact-key"
        return content

    manifest, artifacts = await build_stage_execution(
        AsyncMock(),
        inspection=inspection,
        primary_version=_primary(),
        storage_get=storage_get,
        runtime_metadata={"allow_test_artifacts": True},
    )
    assert manifest["model_version_id"] == "primary-version"
    local_name = manifest["stages"][0]["artifacts"][0]["local_name"]
    assert artifacts == {local_name: content}
    assert manifest["stages"][0]["artifacts"][0]["test_only"] is True
    assert validate_eligibility.await_args.kwargs == {
        "station_id": "station",
        "camera_id": "camera",
    }


@pytest.mark.asyncio
async def test_build_stage_execution_rejects_checksum_mismatch(monkeypatch) -> None:
    entry = A1_MANIFEST["fixtures"][0]
    artifact = {
        "model_version_id": "artifact-version",
        "model_version": entry["artifact"]["model_version"],
        "checksum": "0" * 64,
    }
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.stages.workspace_get",
        AsyncMock(return_value=_recipe(artifact)),
    )
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.stages.registry_repository.get_version",
        AsyncMock(
            return_value=SimpleNamespace(
                id="artifact-version",
                version="v1",
                checksum="1" * 64,
                storage_key="artifact-key",
                status="approved",
                metadata_json={},
            )
        ),
    )
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.stages.validate_recipe_eligibility",
        AsyncMock(),
    )
    with pytest.raises(RuntimeContractError):
        await build_stage_execution(
            AsyncMock(),
            inspection=SimpleNamespace(recipe_version_id="recipe-version"),
            primary_version=_primary(),
            storage_get=AsyncMock(return_value=b"content"),
            runtime_metadata={},
        )


@pytest.mark.asyncio
async def test_inspection_service_forwards_stage_artifacts(monkeypatch) -> None:
    claimed = SimpleNamespace(
        id="inspection-1",
        execution_status=ExecutionStatus.QUEUED.value,
        status=ExecutionStatus.QUEUED.value,
        model_version_id="primary-version",
        model_checksum="primary-checksum",
        model_storage_key="primary-key",
        image_storage_key="image-key",
        image_checksum=hashlib.sha256(b"image").hexdigest(),
        image_content_type="image/png",
        rules_json=[],
        runtime_metadata_json={},
        recipe_version_id="recipe-version",
        attempt_count=1,
        max_attempts=1,
    )
    repo = SimpleNamespace(
        get_by_id=AsyncMock(return_value=claimed),
        claim=AsyncMock(return_value=claimed),
    )
    runtime_client = SimpleNamespace(
        infer=AsyncMock(side_effect=RuntimeContractError("TEST_STOP", "stop"))
    )
    service = inspection_service_module.InspectionService(
        AsyncMock(), repo=repo, storage=SimpleNamespace(), runtime_client=runtime_client
    )
    primary = _primary()
    primary.status = "approved"
    primary.checksum = hashlib.sha256(b"model").hexdigest()
    claimed.model_checksum = primary.checksum
    monkeypatch.setattr(
        service.registry_repository,
        "get_version",
        AsyncMock(return_value=primary),
    )
    monkeypatch.setattr(
        inspection_service_module,
        "_storage_get",
        AsyncMock(side_effect=lambda _storage, key: b"image" if key == "image-key" else b"model"),
    )
    manifest = {
        "contract_version": "1.0",
        "recipe_version_id": "recipe-version",
        "model_id": "model-1",
        "model_version": "v1",
        "model_version_id": "primary-version",
        "stages": [{"provider": "ocr", "options": {}}],
    }
    monkeypatch.setattr(
        inspection_service_module,
        "build_stage_execution",
        AsyncMock(return_value=(manifest, {"stage_0_artifact_0.onnx": b"model"})),
    )
    monkeypatch.setattr(service, "_execution_error", AsyncMock(return_value=SimpleNamespace()))

    await service.execute_inspection("inspection-1")
    assert runtime_client.infer.await_args.kwargs["stage_artifacts"] == {
        "stage_0_artifact_0.onnx": b"model"
    }
    assert runtime_client.infer.await_args.args[0].stage_manifest == manifest


@pytest.mark.asyncio
async def test_successful_stage_response_persists_manifest_and_lineage(monkeypatch) -> None:
    claimed = SimpleNamespace(
        id="inspection-1",
        execution_status=ExecutionStatus.QUEUED.value,
        status=ExecutionStatus.QUEUED.value,
        model_version_id="primary-version",
        model_checksum="primary-checksum",
        model_storage_key="primary-key",
        image_storage_key="image-key",
        image_checksum=hashlib.sha256(b"image").hexdigest(),
        image_content_type="image/png",
        rules_json=[],
        runtime_metadata_json={},
        recipe_version_id="recipe-version",
        attempt_count=1,
        max_attempts=1,
    )
    repo = SimpleNamespace(
        get_by_id=AsyncMock(return_value=claimed),
        claim=AsyncMock(return_value=claimed),
        save_result=AsyncMock(return_value=SimpleNamespace()),
        mark_completed=AsyncMock(),
    )
    primary = _primary()
    primary.status = "approved"
    primary.checksum = hashlib.sha256(b"model").hexdigest()
    claimed.model_checksum = primary.checksum
    stage = {
        "provider": "ocr",
        "ocr": [{"text": "ok", "confidence": 1.0}],
        "model_version_id": "primary-version",
        "model_version": "v1",
        "model_checksum": primary.checksum,
    }
    response = RuntimeInferenceResponse(
        inspection_id=claimed.id,
        model_id="model-1",
        model_version_id=primary.id,
        model_version=primary.version,
        detections=[],
        inference_latency_ms=1,
        runtime_latency_ms=2,
        rule_evaluation={"decision": "PASS", "results": []},
        stage_results=[stage],
        lineage={"stages": [stage]},
    )
    runtime_client = SimpleNamespace(infer=AsyncMock(return_value=response))
    service = inspection_service_module.InspectionService(
        AsyncMock(), repo=repo, storage=SimpleNamespace(), runtime_client=runtime_client
    )
    monkeypatch.setattr(service.registry_repository, "get_version", AsyncMock(return_value=primary))
    monkeypatch.setattr(
        inspection_service_module,
        "_storage_get",
        AsyncMock(side_effect=lambda _storage, key: b"image" if key == "image-key" else b"model"),
    )
    manifest = {
        "contract_version": "1.0",
        "recipe_version_id": "recipe-version",
        "recipe_checksum": "recipe-checksum",
        "model_id": "model-1",
        "model_version": "v1",
        "model_version_id": "primary-version",
        "model_checksum": primary.checksum,
        "attempt_generation": 1,
        "transforms": [],
        "stages": [{"provider": "ocr", "options": {}}],
    }
    monkeypatch.setattr(
        inspection_service_module,
        "build_stage_execution",
        AsyncMock(return_value=(manifest, {})),
    )
    monkeypatch.setattr(
        inspection_service_module, "_observe_execution_metrics", lambda **_kwargs: None
    )
    monkeypatch.setattr(inspection_service_module, "_record_industrial_result", AsyncMock())

    await service.execute_inspection("inspection-1")

    saved = repo.save_result.await_args.kwargs
    assert saved["stage_manifest"] is manifest
    assert saved["stage_results_json"] == [stage]
    assert saved["lineage_json"] == {"stages": [stage]}
