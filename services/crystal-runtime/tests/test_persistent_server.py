"""Tests for the persistent local IPC runtime server.

These tests exercise the IPC server in-process with the deterministic mock
provider. They cover the request/response contract, the bounded coalescing
session cache, attempt fencing, deadlines, overload, eviction, and process
death. No physical camera, GPU, or downloaded model is required.
"""

import asyncio
import base64
import hashlib
import json
import os
import struct
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import onnxruntime as ort
import pytest

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import BoundingBox, Detection, ImageFrame
from crystal_runtime.exceptions import CrystalRuntimeError
from crystal_runtime.inference.mock import MockInferenceProvider
from crystal_runtime.inference.onnx import OnnxObjectDetectionProvider
from crystal_runtime.server import (
    DEFAULT_MAX_MEMORY_BYTES,
    DEFAULT_MAX_QUEUE,
    DEFAULT_MAX_SESSIONS,
    IPCErrorCodes,
    IPCInferenceRequest,
    IPCInferenceResponse,
    PersistentRuntimeServer,
    _install_artifact,
)


def _png_bytes(width: int = 32, height: int = 32) -> bytes:
    image = np.full((height, width, 3), 128, dtype=np.uint8)
    ok, buffer = cv2.imencode(".png", image)
    assert ok
    return buffer.tobytes()


IMAGE_BYTES = _png_bytes()
IMAGE_CHECKSUM = hashlib.sha256(IMAGE_BYTES).hexdigest()
MODEL_CHECKSUM = hashlib.sha256(b"fixture-model").hexdigest()


def _base_request(overrides: dict | None = None) -> dict:
    request = {
        "request_id": "req-1",
        "inspection_id": "insp-1",
        "model_version_id": "version-1",
        "model_version": "v1",
        "model_checksum": MODEL_CHECKSUM,
        "image_checksum": IMAGE_CHECKSUM,
        "image_bytes": base64.b64encode(IMAGE_BYTES).decode("ascii"),
        "provider": "mock",
        "device": "cpu",
        "options": {
            "input_width": 64,
            "input_height": 64,
            "class_names": ["cap", "scratch"],
            "confidence_threshold": 0.25,
            "iou_threshold": 0.45,
            "max_detections": 100,
        },
        "rules": [],
        "attempt_generation": 1,
    }
    if overrides:
        request.update(overrides)
    return request


def test_persistent_primary_anomaly_rule_uses_raw_score_evidence() -> None:
    detection = Detection(
        class_id=0,
        class_name="anomaly",
        confidence=0.2,
        bbox=BoundingBox(x1=0, y1=0, x2=32, y2=32),
        anomaly_score=0.2,
    )

    class Provider:
        name = "anomaly"

        def predict_image(self, _image):
            return [], [detection], 1.0, {}

    request = IPCInferenceRequest.model_validate(
        _base_request(
            {
                "rules": [
                    {
                        "rule_type": "anomaly_threshold",
                        "max_anomaly_score": 0.1,
                    }
                ]
            }
        )
    )
    frame = ImageFrame(
        source="test",
        image=np.zeros((32, 32, 3), dtype=np.uint8),
        width=32,
        height=32,
        channels=3,
    )
    session = SimpleNamespace(
        inference_lock=threading.Lock(),
        provider=Provider(),
        metadata=ModelMetadata(model_id="logical-model", model_version="v1", task="anomaly"),
        key="advanced-session",
    )

    response = PersistentRuntimeServer._evaluate_session(
        object(), request, session, frame, time.perf_counter(), 0.0
    )

    assert response.detections == []
    assert response.rule_evaluation["decision"] == "FAIL"
    assert response.rule_evaluation["results"][0]["details"]["anomaly_score"] == 0.2


def test_persistent_advanced_primary_uses_envelope_checksum_without_option_copy(tmp_path) -> None:
    fixture_dir = Path(__file__).parent / "fixtures" / "anomaly_segmentation_v1"
    manifest = json.loads((fixture_dir / "manifest.json").read_text())
    artifact = next(item for item in manifest["fixtures"] if item["task"] == "anomaly")
    model_bytes = (fixture_dir / artifact["file"]).read_bytes()
    checksum = hashlib.sha256(model_bytes).hexdigest()
    image_bytes = (fixture_dir / manifest["input"]).read_bytes()
    request_data = _base_request(
        {
            "provider": "onnx",
            "model_checksum": checksum,
            "model_bytes": base64.b64encode(model_bytes).decode("ascii"),
            "image_checksum": hashlib.sha256(image_bytes).hexdigest(),
            "image_bytes": base64.b64encode(image_bytes).decode("ascii"),
            "options": {
                "task": "anomaly",
                "signature": artifact["signature"],
                "model_id": "logical-model",
            },
        }
    )
    request = IPCInferenceRequest.model_validate(request_data)

    async def run():
        server, _ = await _start_server(tmp_path)
        try:
            return await server._handle_request(request)
        finally:
            await server.stop()

    response = asyncio.run(run())

    assert response.error_message is None
    assert response.model_version_id == "version-1"
    assert len(response.detections) <= 1


def test_persistent_classification_primary_dispatch_runs_real_onnx(tmp_path) -> None:
    fixture_dir = Path(__file__).parent / "fixtures" / "anomaly_segmentation_v1"
    manifest = json.loads((fixture_dir / "manifest.json").read_text())
    artifact = next(item for item in manifest["fixtures"] if item["task"] == "anomaly")
    model_bytes = (fixture_dir / artifact["file"]).read_bytes()
    image_bytes = (fixture_dir / manifest["input"]).read_bytes()
    signature = {
        **{
            key: artifact["signature"][key]
            for key in (
                "input_name",
                "output_name",
                "input_shape",
                "output_shape",
                "mean",
                "std",
                "preprocessing",
            )
            if key in artifact["signature"]
        },
        "num_classes": 1,
        "class_names": ["good"],
    }
    request = IPCInferenceRequest.model_validate(
        _base_request(
            {
                "provider": "onnx",
                "model_checksum": hashlib.sha256(model_bytes).hexdigest(),
                "model_bytes": base64.b64encode(model_bytes).decode("ascii"),
                "image_checksum": hashlib.sha256(image_bytes).hexdigest(),
                "image_bytes": base64.b64encode(image_bytes).decode("ascii"),
                "options": {
                    "task": "classification",
                    "signature": signature,
                    "model_id": "logical-model",
                },
                "rules": [{"rule_type": "object_presence", "label": "good"}],
            }
        )
    )

    async def run():
        server, _ = await _start_server(tmp_path)
        try:
            return await server._handle_request(request)
        finally:
            await server.stop()

    response = asyncio.run(run())
    assert response.error_message is None
    assert response.detections[0]["class_name"] == "good"
    assert response.rule_evaluation["decision"] == "PASS"


async def _start_server(tmp_path, **kwargs):
    socket_path = str(tmp_path / "runtime.sock")
    server = PersistentRuntimeServer(
        socket_path=socket_path,
        cache_dir=str(tmp_path / "cache"),
        max_sessions=kwargs.get("max_sessions", DEFAULT_MAX_SESSIONS),
        max_memory_bytes=kwargs.get("max_memory_bytes", DEFAULT_MAX_MEMORY_BYTES),
        max_queue=kwargs.get("max_queue", DEFAULT_MAX_QUEUE),
        allowed_uid=os.getuid(),
        runtime_config=kwargs.get("runtime_config"),
    )
    await server.start()
    return server, socket_path


async def _send(socket_path: str, request: dict) -> dict:
    reader, writer = await asyncio.open_unix_connection(socket_path)
    try:
        payload = json.dumps(request).encode("utf-8")
        writer.write(struct.pack("!I", len(payload)) + payload)
        await writer.drain()
        header = await reader.readexactly(4)
        (length,) = struct.unpack("!I", header)
        body = await reader.readexactly(length)
        return json.loads(body)
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except (ConnectionResetError, OSError):
            pass


def test_persistent_server_round_trip_returns_decision_and_lineage(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            response = await _send(socket_path, _base_request())
            assert response["accepted"] is True
            assert response["error_code"] is None
            assert response["model_version_id"] == "version-1"
            assert response["model_version"] == "v1"
            assert response["contract_version"] == "1.0"
            decision = response["rule_evaluation"]["decision"]
            assert decision in {"PASS", "FAIL", "REVIEW"}
            assert isinstance(response["detections"], list)
            lineage = response["lineage"]
            assert lineage["checksum"] == MODEL_CHECKSUM
            assert lineage["provider"] == "mock"
            assert lineage["device"] == "cpu"
            assert response["inference_time_ms"] >= 0.0
            assert response["runtime_latency_ms"] >= 0.0
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_reuses_cached_session_on_hit(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            await _send(socket_path, _base_request())
            assert len(server._cache._sessions) == 1
            await _send(socket_path, _base_request())
            assert len(server._cache._sessions) == 1
            entry = next(iter(server._cache._sessions.values()))
            assert entry.refs == 0
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_keeps_rules_per_request_on_cached_model(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            no_rules = await _send(socket_path, _base_request())
            with_rule = await _send(
                socket_path,
                _base_request(
                    {
                        "request_id": "with-rule",
                        "rules": [{"type": "object_absence", "class_name": "scratch"}],
                    }
                ),
            )
            assert no_rules["rule_evaluation"]["decision"] == "PASS"
            assert with_rule["rule_evaluation"]["decision"] == "FAIL"
            assert len(server._cache._sessions) == 1
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_separates_model_versions(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            first = await _send(socket_path, _base_request())
            changed = await _send(
                socket_path,
                _base_request(
                    {
                        "request_id": "new-version",
                        "model_version_id": "version-2",
                        "model_version": "v2",
                    }
                ),
            )
            assert first["model_version_id"] == "version-1"
            assert changed["model_version_id"] == "version-2"
            assert first["lineage"]["cache_key"] != changed["lineage"]["cache_key"]
            assert len(server._cache._sessions) == 2
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_coalesces_concurrent_cache_misses(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            request = _base_request()
            responses = await asyncio.gather(
                _send(socket_path, request), _send(socket_path, request)
            )
            assert all(r["accepted"] for r in responses)
            assert len(server._cache._sessions) == 1
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_evicts_unused_sessions(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path, max_sessions=1)
        try:
            first = await _send(socket_path, _base_request())
            assert first["accepted"]
            assert len(server._cache._sessions) == 1
            first_key = next(iter(server._cache._sessions))

            second_request = _base_request(
                {"model_checksum": hashlib.sha256(b"model-b").hexdigest()}
            )
            second = await _send(socket_path, second_request)
            assert second["accepted"]
            assert len(server._cache._sessions) == 1
            assert first_key not in server._cache._sessions

            again = await _send(socket_path, _base_request())
            assert again["accepted"]
            assert len(server._cache._sessions) == 1
            assert next(iter(server._cache._sessions)) == first_key
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_rejects_expired_deadline(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            request = _base_request({"deadline_ms": time.time() * 1000.0 - 1000.0})
            response = await _send(socket_path, request)
            assert response["accepted"] is False
            assert response["error_code"] == IPCErrorCodes.RUNTIME_TIMEOUT
        finally:
            await server.stop()

    asyncio.run(run())


def test_expired_request_does_not_advance_attempt_generation(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            expired = await _send(
                socket_path,
                _base_request(
                    {
                        "request_id": "expired",
                        "attempt_generation": 3,
                        "deadline_ms": time.time() * 1000 - 1,
                    }
                ),
            )
            current = await _send(socket_path, _base_request({"attempt_generation": 2}))
            assert expired["error_code"] == IPCErrorCodes.RUNTIME_TIMEOUT
            assert current["accepted"] is True
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_rejects_invalid_request(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            bad = _base_request()
            del bad["model_checksum"]
            response = await _send(socket_path, bad)
            assert response["accepted"] is False
            assert response["error_code"] == IPCErrorCodes.INVALID_REQUEST
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_fences_stale_attempt_generation(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            first = await _send(socket_path, _base_request({"attempt_generation": 1}))
            assert first["accepted"] is True

            stale = await _send(
                socket_path, _base_request({"attempt_generation": 0, "request_id": "req-stale"})
            )
            assert stale["accepted"] is False
            assert stale["error_code"] == IPCErrorCodes.STALE_ATTEMPT

            current = await _send(
                socket_path, _base_request({"attempt_generation": 2, "request_id": "req-current"})
            )
            assert current["accepted"] is True
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_process_death_refuses_connections(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        await server.stop()
        with pytest.raises((ConnectionRefusedError, FileNotFoundError, OSError)):
            await asyncio.open_unix_connection(socket_path)

    asyncio.run(run())


def test_persistent_server_keeps_timed_out_session_pinned(tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    original_predict = MockInferenceProvider.predict

    def slow_predict(self, image):
        entered.set()
        release.wait(timeout=2)
        return original_predict(self, image)

    monkeypatch.setattr(MockInferenceProvider, "predict", slow_predict)

    async def run() -> None:
        server, socket_path = await _start_server(tmp_path, max_sessions=1)
        try:
            first = asyncio.create_task(
                _send(
                    socket_path,
                    _base_request({"deadline_ms": time.time() * 1000 + 100}),
                )
            )
            for _ in range(100):
                if entered.is_set():
                    break
                await asyncio.sleep(0.005)
            assert entered.is_set()
            timed_out = await first
            assert timed_out["error_code"] == IPCErrorCodes.RUNTIME_TIMEOUT
            other = await _send(
                socket_path,
                _base_request(
                    {
                        "inspection_id": "other",
                        "model_checksum": hashlib.sha256(b"other").hexdigest(),
                    }
                ),
            )
            assert other["error_code"] == IPCErrorCodes.SESSION_LOAD_FAILED
        finally:
            release.set()
            await asyncio.sleep(0.02)
            await server.stop()

    asyncio.run(run())


def test_persistent_server_counts_timed_out_inference_against_queue(tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    original_predict = MockInferenceProvider.predict

    def slow_predict(self, image):
        entered.set()
        release.wait(timeout=2)
        return original_predict(self, image)

    monkeypatch.setattr(MockInferenceProvider, "predict", slow_predict)

    async def run() -> None:
        server, socket_path = await _start_server(tmp_path, max_queue=1)
        try:
            first = asyncio.create_task(
                _send(socket_path, _base_request({"deadline_ms": time.time() * 1000 + 100}))
            )
            for _ in range(100):
                if entered.is_set():
                    break
                await asyncio.sleep(0.005)
            assert entered.is_set()
            assert (await first)["error_code"] == IPCErrorCodes.RUNTIME_TIMEOUT
            overloaded = await _send(socket_path, _base_request({"inspection_id": "other"}))
            assert overloaded["error_code"] == IPCErrorCodes.OVERLOAD
        finally:
            release.set()
            await asyncio.sleep(0.02)
            await server.stop()

    asyncio.run(run())


def test_persistent_server_rejects_unimplemented_stage_manifest(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            response = await _send(socket_path, _base_request({"stage_manifest": {}}))
            assert response["accepted"] is False
            assert response["error_code"] == IPCErrorCodes.INVALID_REQUEST
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_rejects_gpu_without_enabled_profile(tmp_path):
    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            response = await _send(
                socket_path,
                _base_request({"provider": "onnx", "device": "cuda:0"}),
            )
            assert response["accepted"] is False
            assert response["error_code"] == IPCErrorCodes.PROVIDER_DEVICE_UNSUPPORTED
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_classifies_missing_cuda_provider(tmp_path):
    if "CUDAExecutionProvider" in ort.get_available_providers():
        pytest.skip("CUDA provider is installed")
    fixture = (
        Path(__file__).resolve().parents[3] / "tests/fixtures/crystal/onnx_v1/yolo_v8_chw.onnx"
    )
    model_bytes = fixture.read_bytes()

    async def run() -> None:
        server, socket_path = await _start_server(
            tmp_path, runtime_config=RuntimeConfig(execution_profile="gpu")
        )
        try:
            response = await _send(
                socket_path,
                _base_request(
                    {
                        "provider": "onnx",
                        "device": "cuda:0",
                        "model_bytes": base64.b64encode(model_bytes).decode(),
                        "model_checksum": hashlib.sha256(model_bytes).hexdigest(),
                    }
                ),
            )
            assert response["error_code"] == IPCErrorCodes.PROVIDER_DEVICE_UNSUPPORTED
            assert "CUDAExecutionProvider" in response["error_message"]
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_does_not_change_existing_socket_directory(tmp_path):
    tmp_path.chmod(0o755)

    async def run() -> None:
        private_dir = tmp_path / "private"
        server = PersistentRuntimeServer(
            socket_path=str(private_dir / "runtime.sock"),
            cache_dir=str(tmp_path / "cache"),
            allowed_uid=os.getuid(),
        )
        await server.start()
        try:
            assert tmp_path.stat().st_mode & 0o777 == 0o755
            assert private_dir.stat().st_mode & 0o777 == 0o700
            assert server.socket_path.stat().st_mode & 0o777 == 0o600
        finally:
            await server.stop()

    asyncio.run(run())


def test_persistent_server_rejects_public_socket_directory(tmp_path):
    tmp_path.chmod(0o755)

    async def run() -> None:
        server = PersistentRuntimeServer(socket_path=str(tmp_path / "runtime.sock"))
        with pytest.raises(CrystalRuntimeError, match="Socket directory must be private"):
            await server.start()
        assert tmp_path.stat().st_mode & 0o777 == 0o755

    asyncio.run(run())


def test_persistent_server_rejects_public_artifact_cache(tmp_path):
    tmp_path.chmod(0o755)
    model = b"private model"
    with pytest.raises(CrystalRuntimeError, match="Artifact cache directory must be private"):
        _install_artifact(model, hashlib.sha256(model).hexdigest(), tmp_path)


def test_persistent_server_deadline_during_cold_model_load(tmp_path, monkeypatch):
    fixture = (
        Path(__file__).resolve().parents[3] / "tests/fixtures/crystal/onnx_v1/yolo_v8_chw.onnx"
    )
    model_bytes = fixture.read_bytes()
    entered = threading.Event()
    release = threading.Event()
    original_load = OnnxObjectDetectionProvider.load

    def slow_load(self, path):
        entered.set()
        release.wait(timeout=2)
        return original_load(self, path)

    monkeypatch.setattr(OnnxObjectDetectionProvider, "load", slow_load)

    async def run() -> None:
        server, socket_path = await _start_server(tmp_path)
        try:
            request = _base_request(
                {
                    "provider": "onnx",
                    "model_bytes": base64.b64encode(model_bytes).decode(),
                    "model_checksum": hashlib.sha256(model_bytes).hexdigest(),
                    "options": {
                        "output_format": "yolo_v8",
                        "output_layout": "chw",
                        "class_names": ["dent", "scratch"],
                    },
                    "deadline_ms": time.time() * 1000 + 100,
                }
            )
            first = asyncio.create_task(_send(socket_path, request))
            for _ in range(100):
                if entered.is_set():
                    break
                await asyncio.sleep(0.005)
            assert entered.is_set()
            response = await asyncio.wait_for(first, timeout=0.5)
            assert response["error_code"] == IPCErrorCodes.RUNTIME_TIMEOUT
            assert len(server._cache._pending_loads) == 1
        finally:
            release.set()
            for _ in range(100):
                if not server._cache._pending_loads:
                    break
                await asyncio.sleep(0.005)
            assert not server._cache._pending_loads
            assert all(entry.refs == 0 for entry in server._cache._sessions.values())
            await server.stop()

    asyncio.run(run())


def test_ipc_request_and_response_schemas_round_trip() -> None:
    request = IPCInferenceRequest(
        request_id="req-1",
        inspection_id="insp-1",
        model_version_id="version-1",
        model_version="v1",
        model_checksum=MODEL_CHECKSUM,
        image_checksum=IMAGE_CHECKSUM,
        image_bytes=base64.b64encode(IMAGE_BYTES).decode("ascii"),
        provider="mock",
        device="cpu",
        options={"input_width": 64, "input_height": 64},
        attempt_generation=3,
    )
    payload = request.model_dump_json()
    reparsed = IPCInferenceRequest.model_validate_json(payload)
    assert reparsed.attempt_generation == 3
    assert reparsed.provider == "mock"

    response = IPCInferenceResponse(
        request_id="req-1",
        inspection_id="insp-1",
        model_version_id="version-1",
        model_version="v1",
        accepted=True,
    )
    assert response.model_dump()["accepted"] is True
