"""Validated stage manifests, artifact resolution, and continuous execution."""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from crystal_runtime.exceptions import CrystalRuntimeError

RUNTIME_TESTS = Path(__file__).parent
A1 = RUNTIME_TESTS / "fixtures" / "anomaly_segmentation_v1"
MEASUREMENT = RUNTIME_TESTS / "fixtures" / "measurement_v1"
OCR = RUNTIME_TESTS / "fixtures" / "ocr_v1"
A1_MANIFEST = json.loads((A1 / "manifest.json").read_text())


def _image(path: Path) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert image is not None
    return image


def _anomaly_parts():
    entry = A1_MANIFEST["fixtures"][0]
    artifact = {
        "key": "model",
        **entry["artifact"],
        "local_name": "model.onnx",
    }
    stage = {
        "provider": "anomaly",
        "artifacts": [artifact],
        "signature": entry["signature"],
    }
    manifest = {
        "contract_version": "1.0",
        "recipe_version_id": "recipe-v1",
        "recipe_checksum": f"crystal-recipe-checksum-v1:{'0' * 64}",
        "attempt_generation": 1,
        "transforms": [{"kind": "identity", "reversible": True}],
        "model_id": "fixture-model",
        "model_version": "fixture-v1",
        "model_version_id": entry["artifact"]["model_version_id"],
        "model_checksum": entry["artifact"]["checksum"],
        "stages": [stage],
    }
    return entry, artifact, manifest


def _frame(image: np.ndarray):
    from crystal_runtime.contracts import ImageFrame

    return ImageFrame(
        source="gold",
        image=image,
        width=image.shape[1],
        height=image.shape[0],
        channels=image.shape[2],
    )


def test_one_shot_manifest_executes_real_anomaly_artifact(tmp_path) -> None:
    from crystal_runtime.artifact_resolver import LocalArtifactResolver
    from crystal_runtime.pipeline.stages import StageExecutor
    from crystal_runtime.stage_manifest import StageExecutionManifest

    entry, artifact, manifest = _anomaly_parts()
    (tmp_path / "model.onnx").write_bytes((A1 / entry["file"]).read_bytes())
    executor = StageExecutor(resolver=LocalArtifactResolver(tmp_path), allow_test_artifacts=True)
    result = executor.run(
        _image(A1 / A1_MANIFEST["input"]), StageExecutionManifest.model_validate(manifest)
    )
    assert result.detections[0].anomaly_score == pytest.approx(0.9)
    assert result.stages[0].model_version_id == entry["artifact"]["model_version_id"]
    assert result.stages[0].model_checksum == entry["artifact"]["checksum"]
    assert result.stages[0].provider == "anomaly"
    assert result.stages[0].runtime["execution_provider"] == "CPUExecutionProvider"
    assert result.stages[0].inference_time_ms >= 0


def test_measurement_stage_manifest_preserves_physical_lineage() -> None:
    from crystal_runtime.artifact_resolver import LocalArtifactResolver
    from crystal_runtime.pipeline.stages import StageExecutor
    from crystal_runtime.stage_manifest import StageExecutionManifest

    calibration = json.loads((MEASUREMENT / "calibration.json").read_text())
    reference = json.loads((MEASUREMENT / "reference.json").read_text())
    manifest = StageExecutionManifest.model_validate(
        {
            "contract_version": "1.0",
            "recipe_version_id": "recipe-v1",
            "model_id": "fixture-model",
            "model_version": "fixture-v1",
            "model_version_id": "model-version",
            "stages": [
                {
                    "provider": "measurement",
                    "calibration": calibration,
                    "request": reference["request"],
                }
            ],
        }
    )
    executor = StageExecutor(resolver=LocalArtifactResolver(MEASUREMENT))
    result = executor.run(_image(MEASUREMENT / "gold.png"), manifest)
    assert result.stages[0].measurements[0].value == pytest.approx(10.0)
    assert result.stages[0].calibration_version_id == calibration["calibration_version_id"]
    assert result.detections[0].measurements["edge_length"] == pytest.approx(10.0)


def test_ocr_stage_manifest_uses_real_engine_and_confidence() -> None:
    from crystal_runtime.artifact_resolver import LocalArtifactResolver
    from crystal_runtime.pipeline.stages import StageExecutor
    from crystal_runtime.stage_manifest import StageExecutionManifest

    manifest = StageExecutionManifest.model_validate(
        {
            "contract_version": "1.0",
            "recipe_version_id": "recipe-v1",
            "model_id": "fixture-model",
            "model_version": "fixture-v1",
            "model_version_id": "model-version",
            "stages": [{"provider": "ocr", "options": {}}],
        }
    )
    executor = StageExecutor(resolver=LocalArtifactResolver(OCR))
    result = executor.run(_image(OCR / "gold.png"), manifest)
    assert result.stages[0].ocr[0].text == "SN-123"
    assert result.stages[0].ocr[0].accepted is True
    assert result.detections[0].text == "SN-123"


def test_remote_resolver_caches_artifacts_and_calibration_by_lineage() -> None:
    from crystal_runtime.artifact_resolver import RemoteArtifactResolver
    from crystal_runtime.stage_manifest import CalibrationReference, StageArtifact

    entry = A1_MANIFEST["fixtures"][0]
    content = (A1 / entry["file"]).read_bytes()
    client = Mock()
    client.get_artifact_bytes.return_value = content
    client.get_calibration.return_value = json.loads((MEASUREMENT / "calibration.json").read_text())
    resolver = RemoteArtifactResolver(client)
    artifact = StageArtifact.model_validate(
        {**entry["artifact"], "key": "model", "local_name": None}
    )
    first = resolver.resolve(artifact)
    second = resolver.resolve(artifact)
    assert first == second
    assert client.get_artifact_bytes.call_count == 1
    assert hashlib.sha256(first.read_bytes()).hexdigest() == artifact.checksum

    reference = CalibrationReference.model_validate(
        {
            "calibration_version_id": "calibration-fixture-v1",
            "calibration_checksum": json.loads((MEASUREMENT / "calibration.json").read_text())[
                "checksum"
            ],
        }
    )
    resolver.calibration(reference)
    resolver.calibration(reference)
    assert client.get_calibration.call_count == 1


def test_remote_resolver_rejects_checksum_mismatch() -> None:
    from crystal_runtime.artifact_resolver import RemoteArtifactResolver
    from crystal_runtime.stage_manifest import StageArtifact

    entry = A1_MANIFEST["fixtures"][0]
    client = Mock()
    client.get_artifact_bytes.return_value = b"wrong artifact"
    resolver = RemoteArtifactResolver(client)
    artifact = StageArtifact.model_validate(
        {**entry["artifact"], "key": "model", "local_name": None}
    )
    with pytest.raises(CrystalRuntimeError):
        resolver.resolve(artifact)


def test_artifact_stage_fails_closed_without_resolver() -> None:
    from crystal_runtime.pipeline.stages import StageExecutor
    from crystal_runtime.stage_manifest import StageExecutionManifest

    _, _, manifest = _anomaly_parts()
    with pytest.raises(CrystalRuntimeError):
        StageExecutor().run(
            _image(A1 / A1_MANIFEST["input"]), StageExecutionManifest.model_validate(manifest)
        )


def test_continuous_pipeline_executes_recipe_stages(tmp_path) -> None:
    from crystal_runtime.artifact_resolver import LocalArtifactResolver
    from crystal_runtime.config import RuntimeConfig
    from crystal_runtime.contracts import ActiveRecipe
    from crystal_runtime.pipeline.continuous import ContinuousPipeline
    from crystal_runtime.pipeline.stages import StageExecutor

    entry, _, manifest = _anomaly_parts()
    (tmp_path / "model.onnx").write_bytes((A1 / entry["file"]).read_bytes())
    recipe = ActiveRecipe.model_validate(
        {
            **manifest,
            "stages": manifest["stages"],
            "model_metadata": {},
        }
    )
    publisher = Mock()
    executor = StageExecutor(resolver=LocalArtifactResolver(tmp_path), allow_test_artifacts=True)
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(),
        provider=Mock(),
        source=Mock(),
        pipeline=Mock(),
        event_publisher=publisher,
        stage_executor=executor,
    )
    pipeline.set_recipe(recipe)
    image = _image(A1 / A1_MANIFEST["input"])
    try:
        result = pipeline.trigger(_frame(image), timeout=1.0)
        assert result.detections[0].anomaly_score == pytest.approx(0.9)
        assert result.stage_results[0]["model_checksum"] == entry["artifact"]["checksum"]
        assert result.stage_results[0]["runtime"]["execution_provider"] == "CPUExecutionProvider"
        assert result.stage_results[0]["inference_time_ms"] >= 0
    finally:
        pipeline.close()


def test_cli_one_shot_stage_manifest_executes_and_emits_lineage(tmp_path, capsys) -> None:
    from crystal_runtime.cli import main as cli_main

    entry, _, manifest = _anomaly_parts()
    (tmp_path / "model.onnx").write_bytes((A1 / entry["file"]).read_bytes())
    exit_code = cli_main(
        [
            "--image",
            str(A1 / A1_MANIFEST["input"]),
            "--stage-manifest",
            json.dumps(manifest),
            "--artifact-dir",
            str(tmp_path),
            "--allow-test-artifacts",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["detections"][0]["anomaly_score"] == pytest.approx(0.9)
    assert payload["model_version_id"] == entry["artifact"]["model_version_id"]
    assert payload["stage_results"][0]["model_checksum"] == entry["artifact"]["checksum"]
    assert payload["runtime"]["stage_runtime"][0]["execution_provider"] == "CPUExecutionProvider"


def test_runtime_client_fetches_authenticated_artifacts_and_calibration() -> None:
    from crystal_runtime.communication.api_client import RuntimeAPIClient

    artifact = b"artifact-bytes"
    calibration = {"id": "cal-1", "status": "approved"}
    requests = []

    class Response:
        status = 200

        def __init__(self, content: bytes):
            self.content = content

        def read(self, size: int = -1) -> bytes:
            return self.content if size < 0 else self.content[:size]

        def close(self) -> None:
            return None

    def opener(request, timeout):
        requests.append((request, timeout))
        if "/artifacts/" in request.full_url:
            return Response(artifact)
        return Response(json.dumps(calibration).encode())

    client = RuntimeAPIClient(
        "http://control.test/api/v1/crystal", token="runtime-token", opener=opener
    )
    assert client.get_artifact_bytes("model-1") == artifact
    assert client.get_calibration("cal-1") == calibration
    assert all(
        request.get_header("Authorization") == "Bearer runtime-token" for request, _ in requests
    )
    assert requests[0][0].full_url.endswith("/cameras/runtime/artifacts/model-1")
    assert requests[1][0].full_url.endswith("/cameras/runtime/calibrations/cal-1")
