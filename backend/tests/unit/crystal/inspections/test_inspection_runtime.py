"""Backend-side runtime contract and evidence validation tests."""

import asyncio
import base64
import hashlib
import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.inspections import service as inspection_service
from backend.modules.crystal.inspections.runtime import (
    IPCInferenceResponse,
    PersistentRuntimeClient,
    RuntimeContractError,
    RuntimeInferenceRequest,
    RuntimeInferenceResponse,
    SubprocessRuntimeClient,
)
from backend.modules.crystal.inspections.schemas import InspectionRuleSchema, StageLineageError
from backend.modules.crystal.inspections.service import validate_image_upload

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_versioned_runtime_response_contract() -> None:

    response = RuntimeInferenceResponse.model_validate(
        {
            "contract_version": "1.0",
            "inspection_id": "inspection-1",
            "model_version_id": "version-1",
            "model_version": "v1",
            "detections": [
                {
                    "class_id": 0,
                    "class_name": "cap",
                    "confidence": 0.95,
                    "bbox": [1.0, 2.0, 3.0, 4.0],
                }
            ],
            "inference_latency_ms": 12.5,
            "runtime_latency_ms": 20.0,
            "rule_evaluation": {"decision": "PASS", "results": []},
        }
    )

    assert response.contract_version == "1.0"
    assert response.detections[0].class_name == "cap"
    assert response.rule_evaluation.decision.value == "PASS"


def test_runtime_response_rejects_invalid_detection() -> None:

    with pytest.raises(ValueError):
        RuntimeInferenceResponse.model_validate(
            {
                "contract_version": "1.0",
                "inspection_id": "inspection-1",
                "model_version_id": "version-1",
                "model_version": "v1",
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "cap",
                        "confidence": 1.5,
                        "bbox": [1.0, 2.0],
                    }
                ],
                "inference_latency_ms": 1.0,
                "runtime_latency_ms": 2.0,
                "rule_evaluation": {"decision": "PASS", "results": []},
            }
        )


def test_image_upload_validation_checks_signature_and_checksum() -> None:

    result = validate_image_upload(PNG_1X1, "image/png", "evidence.png")

    assert result.extension == ".png"
    assert result.size_bytes == len(PNG_1X1)
    assert result.checksum == hashlib.sha256(PNG_1X1).hexdigest()


def test_image_upload_validation_rejects_non_image_bytes() -> None:

    with pytest.raises(ValueError, match="image"):
        validate_image_upload(b"not an image", "image/png", "evidence.png")


@pytest.mark.parametrize(
    "rule",
    [
        {"type": "object_count", "class_name": "screw"},
        {"type": "max_defects", "class_name": "dent"},
    ],
)
def test_rule_schema_requires_explicit_count_limits(rule: dict) -> None:

    with pytest.raises(ValueError):
        InspectionRuleSchema.model_validate(rule)


def _runtime_request():

    return RuntimeInferenceRequest(
        inspection_id="inspection-1",
        model_version_id="version-1",
        model_version="v1",
        image_storage_key="image-key",
        image_checksum="image-checksum",
        image_content_type="image/png",
        model_storage_key="model-key",
        model_checksum="model-checksum",
        runtime={"provider": "mock"},
        rules=[],
    )


def test_subprocess_command_includes_contract_identity() -> None:

    command = SubprocessRuntimeClient(command=["crystal-runtime"])._command_for(
        _runtime_request(), Path("image.png"), Path("model.onnx")
    )

    assert command[command.index("--contract-version") + 1] == "1.0"
    assert command[command.index("--inspection-id") + 1] == "inspection-1"


def test_subprocess_forwards_normalization_metadata() -> None:

    request = _runtime_request()
    request.runtime.update({"mean": [1.0, 2.0, 3.0], "std": [4.0, 5.0, 6.0]})
    command = SubprocessRuntimeClient(command=["crystal-runtime"])._command_for(
        request, Path("image.png"), Path("model.onnx")
    )

    mean_index = command.index("--mean")
    std_index = command.index("--std")
    assert command[mean_index + 1 : mean_index + 4] == ["1.0", "2.0", "3.0"]
    assert command[std_index + 1 : std_index + 4] == ["4.0", "5.0", "6.0"]


def test_subprocess_forwards_primary_task_signature_and_checksum() -> None:
    request = _runtime_request()
    request.runtime.update(
        {
            "task": "classification",
            "signature": {
                "input_name": "image",
                "output_name": "scores",
                "input_shape": [1, 3, 224, 224],
                "output_shape": [1, 3],
                "num_classes": 3,
                "class_names": ["good", "scratch", "dent"],
            },
        }
    )
    command = SubprocessRuntimeClient(command=["crystal-runtime"])._command_for(
        request, Path("image.png"), Path("model.onnx")
    )

    assert command[command.index("--task") + 1] == "classification"
    assert command[command.index("--model-checksum") + 1] == request.model_checksum
    signature = json.loads(command[command.index("--signature") + 1])
    assert signature["class_names"] == ["good", "scratch", "dent"]


@pytest.mark.asyncio
async def test_persistent_client_forwards_task_options_without_checksum_copy(tmp_path) -> None:
    captured = []

    async def handle(reader, writer):
        size = int.from_bytes(await reader.readexactly(4), "big")
        request = json.loads(await reader.readexactly(size))
        captured.append(request)
        response = IPCInferenceResponse(
            request_id=request["request_id"],
            inspection_id=request["inspection_id"],
            model_id=request["model_id"],
            model_version_id=request["model_version_id"],
            model_version=request["model_version"],
            inference_time_ms=1.0,
            runtime_latency_ms=2.0,
            rule_evaluation={"decision": "PASS", "results": []},
            lineage={"checksum": request["model_checksum"]},
            attempt_generation=request["attempt_generation"],
            accepted=True,
        )
        payload = response.model_dump_json().encode()
        writer.write(len(payload).to_bytes(4, "big") + payload)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    socket_path = tmp_path / "runtime.sock"
    server = await asyncio.start_unix_server(handle, path=str(socket_path))
    request = _runtime_request()
    request.runtime.update(
        {
            "provider": "onnx",
            "task": "classification",
            "model_id": "logical-model",
            "signature": {
                "input_name": "image",
                "output_name": "scores",
                "input_shape": [1, 3, 224, 224],
                "output_shape": [1, 3],
                "num_classes": 3,
            },
        }
    )
    try:
        await PersistentRuntimeClient(str(socket_path)).infer(
            request,
            image_bytes=b"image",
            model_bytes=b"model",
            attempt_generation=4,
        )
    finally:
        server.close()
        await server.wait_closed()

    assert captured[0]["options"]["task"] == "classification"
    assert captured[0]["options"]["signature"]["num_classes"] == 3
    assert "model_checksum" not in captured[0]["options"]


def test_subprocess_rejects_missing_wire_identity(monkeypatch) -> None:

    payload = {
        "model_id": "version-1",
        "model_version": "v1",
        "detections": [],
        "inference_time_ms": 1.0,
        "latency": {"total_ms": 2.0},
        "rule_evaluation": {"decision": "PASS", "results": []},
    }
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.runtime.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        ),
    )
    client = SubprocessRuntimeClient(command=["crystal-runtime"])

    with pytest.raises(RuntimeContractError, match="contract"):
        asyncio.run(
            client.infer(
                _runtime_request(),
                image_bytes=b"image",
                model_bytes=b"model",
            )
        )


@pytest.mark.asyncio
async def test_staging_does_not_block_loop_and_cancellation_keeps_files_until_exit(monkeypatch):
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    original_write = Path.write_bytes
    observed_paths = []

    def blocked_write(path, data):
        observed_paths.append(path)
        entered.set()
        assert release.wait(5)
        return original_write(path, data)

    def run(command, **_kwargs):
        image_path = Path(command[command.index("--image") + 1])
        assert image_path.read_bytes() == b"image"
        finished.set()
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    monkeypatch.setattr(Path, "write_bytes", blocked_write)
    monkeypatch.setattr("backend.modules.crystal.inspections.runtime.subprocess.run", run)
    client = SubprocessRuntimeClient(command=["crystal-runtime"])
    task = asyncio.create_task(
        client.infer(_runtime_request(), image_bytes=b"image", model_bytes=None)
    )
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert observed_paths[0].parent.exists()
    finally:
        release.set()
    assert await asyncio.to_thread(finished.wait, 1)
    # The subprocess runs before the thread removes its temporary directory.
    for _ in range(100):
        if not observed_paths[0].parent.exists():
            break
        await asyncio.sleep(0.01)
    assert not observed_paths[0].parent.exists()


@pytest.mark.asyncio
async def test_real_runtime_wall_timeout_is_retryable():

    client = SubprocessRuntimeClient(
        command=[sys.executable, "-I", "-c", "import time; time.sleep(5)"],
        timeout_seconds=0.1,
    )
    with pytest.raises(RuntimeContractError) as error:
        await client.infer(_runtime_request(), image_bytes=PNG_1X1, model_bytes=b"fixture")
    assert error.value.code == "RUNTIME_TIMEOUT"
    assert error.value.retryable


@pytest.mark.asyncio
async def test_real_sigkill_is_classified_as_retryable() -> None:
    client = SubprocessRuntimeClient(
        command=[
            sys.executable,
            "-I",
            "-c",
            "import os, signal; os.kill(os.getpid(), signal.SIGKILL)",
        ],
        timeout_seconds=2,
    )

    with pytest.raises(RuntimeContractError) as error:
        await client.infer(_runtime_request(), image_bytes=PNG_1X1, model_bytes=b"fixture")

    assert error.value.code == "RUNTIME_FAILED"
    assert error.value.retryable is True


@pytest.mark.asyncio
@pytest.mark.parametrize("code,retryable", [(1, False), (2, False), (-9, True)])
async def test_runtime_exit_classification_uses_exit_status(monkeypatch, code, retryable):

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=code,
            stdout="",
            stderr="credential=not-for-storage",
        ),
    )
    with pytest.raises(RuntimeContractError) as error:
        await SubprocessRuntimeClient(command=["runtime"]).infer(
            _runtime_request(),
            image_bytes=PNG_1X1,
            model_bytes=b"fixture",
        )
    assert error.value.retryable is retryable
    assert "credential" not in str(error.value)


def test_subprocess_command_forwards_model_version_id() -> None:
    request = _runtime_request()

    command = SubprocessRuntimeClient(command=["crystal-runtime"])._command_for(
        request, Path("image.png"), Path("model.onnx")
    )

    assert command[command.index("--model-version-id") + 1] == "version-1"


@pytest.mark.asyncio
async def test_subprocess_rejects_mismatched_model_version_id(monkeypatch) -> None:
    payload = {
        "contract_version": "1.0",
        "inspection_id": "inspection-1",
        "model_id": "version-1",
        "model_version_id": "another-version",
        "model_version": "v1",
        "detections": [],
        "inference_time_ms": 1.0,
        "latency": {"total_ms": 2.0},
        "rule_evaluation": {"decision": "PASS", "results": []},
    }
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        ),
    )

    with pytest.raises(RuntimeContractError) as error:
        await SubprocessRuntimeClient(command=["crystal-runtime"]).infer(
            _runtime_request(), image_bytes=PNG_1X1, model_bytes=b"fixture"
        )
    assert error.value.code == "RUNTIME_CONTRACT_INVALID"


@pytest.mark.asyncio
async def test_subprocess_accepts_legacy_response_without_version_id(monkeypatch) -> None:
    payload = {
        "contract_version": "1.0",
        "inspection_id": "inspection-1",
        "model_id": "version-1",
        "model_version": "v1",
        "detections": [],
        "inference_time_ms": 1.0,
        "latency": {"total_ms": 2.0},
        "rule_evaluation": {"decision": "PASS", "results": []},
    }
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        ),
    )

    response = await SubprocessRuntimeClient(command=["crystal-runtime"]).infer(
        _runtime_request(), image_bytes=PNG_1X1, model_bytes=b"fixture"
    )

    assert response.model_version_id == "version-1"
    assert response.decision.value == "PASS"


@pytest.mark.asyncio
async def test_subprocess_preserves_actual_provider_in_existing_lineage(monkeypatch) -> None:
    payload = {
        "contract_version": "1.0",
        "inspection_id": "inspection-1",
        "model_id": "version-1",
        "model_version_id": "version-1",
        "model_version": "v1",
        "provider": "onnx-cpu",
        "detections": [],
        "inference_time_ms": 1.0,
        "latency": {"total_ms": 2.0},
        "rule_evaluation": {"decision": "PASS", "results": []},
    }
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        ),
    )
    request = _runtime_request()
    request.runtime["provider"] = "onnx"

    response = await SubprocessRuntimeClient(command=["crystal-runtime"]).infer(
        request, image_bytes=PNG_1X1, model_bytes=b"fixture"
    )

    assert response.lineage["provider"] == "onnx-cpu"


@pytest.mark.asyncio
async def test_invalid_stage_evidence_precedes_terminal_status_update(monkeypatch) -> None:
    save_result = AsyncMock(side_effect=StageLineageError("invalid stage evidence"))
    update_result = AsyncMock()
    monkeypatch.setattr(
        inspection_service.repository.InspectionRepository,
        "save_result",
        save_result,
    )
    monkeypatch.setattr(
        inspection_service.repository,
        "update_inspection_result",
        update_result,
    )
    inspection = SimpleNamespace(execution_status="RUNNING")
    response = RuntimeInferenceResponse(
        inspection_id="inspection-1",
        model_version_id="version-1",
        model_version="v1",
        rule_evaluation={"decision": "PASS", "results": []},
        stage_results=[{"provider": "measurement"}],
    )

    with pytest.raises(StageLineageError, match="invalid stage evidence"):
        await inspection_service.persist_runtime_result(
            AsyncMock(),
            inspection,
            response,
            stage_manifest={"stages": [{"provider": "measurement"}]},
        )

    save_result.assert_awaited_once()
    update_result.assert_not_awaited()


def test_stage_manifest_does_not_override_configured_provider() -> None:
    request = _runtime_request()
    request.runtime["provider"] = "onnx"
    request.stage_manifest = {"stages": [{"provider": "ocr", "options": {}}]}

    provider = SubprocessRuntimeClient._provider_for_request(request.runtime, Path("model.onnx"))

    assert provider == "onnx"


def test_stage_response_contract_preserves_structured_results() -> None:
    response = RuntimeInferenceResponse.model_validate(
        {
            "contract_version": "1.0",
            "inspection_id": "inspection-1",
            "model_id": "version-1",
            "model_version_id": "version-1",
            "model_version": "v1",
            "detections": [],
            "inference_latency_ms": 1.0,
            "runtime_latency_ms": 2.0,
            "rule_evaluation": {"decision": "PASS", "results": []},
            "stage_results": [{"provider": "ocr", "model_checksum": "abc"}],
            "lineage": {"stages": []},
        }
    )
    assert response.stage_results[0]["provider"] == "ocr"
    assert response.lineage == {"stages": []}


def test_subprocess_stage_manifest_materializes_bounded_artifacts(monkeypatch) -> None:
    manifest = {
        "contract_version": "1.0",
        "recipe_version_id": "recipe-1",
        "model_id": "model-1",
        "model_version": "v1",
        "model_version_id": "version-1",
        "stages": [{"provider": "ocr", "options": {}}],
    }
    request = RuntimeInferenceRequest(
        **_runtime_request().model_dump() | {"stage_manifest": manifest}
    )
    observed = {}

    def run(command, **_kwargs):
        artifact_dir = Path(command[command.index("--artifact-dir") + 1])
        observed["artifact"] = (artifact_dir / "model.onnx").read_bytes()
        observed["manifest"] = json.loads(command[command.index("--stage-manifest") + 1])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    SubprocessRuntimeClient(command=["crystal-runtime"])._run_subprocess(
        request,
        b"image",
        None,
        stage_artifacts={"model.onnx": b"model"},
    )
    assert observed["artifact"] == b"model"
    assert observed["manifest"] == manifest
