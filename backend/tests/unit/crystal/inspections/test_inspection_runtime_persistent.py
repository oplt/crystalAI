"""Backend tests for the persistent local IPC runtime client.

The persistent client is exercised against fake Unix-domain socket servers so it
does not depend on the runtime service package (cv2/structlog) or a real
persistent server process. It covers response mapping, attempt fencing, timeouts,
malformed responses, server errors, and unavailability rollback.
"""

import asyncio
import base64
import hashlib
import json
import struct
from pathlib import Path

import pytest
from backend.core.config import settings
from backend.modules.crystal.inspections.runtime import (
    IPCErrorCodes,
    IPCInferenceRequest,
    PersistentRuntimeClient,
    RuntimeContractError,
    RuntimeInferenceRequest,
    RuntimeInferenceResponse,
    SubprocessRuntimeClient,
)
from backend.modules.crystal.inspections.service import _validated_runtime_metadata

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _runtime_request() -> RuntimeInferenceRequest:
    return RuntimeInferenceRequest(
        inspection_id="inspection-1",
        model_version_id="version-1",
        model_version="v1",
        image_storage_key="image-key",
        image_checksum=hashlib.sha256(PNG_1X1).hexdigest(),
        image_content_type="image/png",
        model_storage_key="model-key",
        model_checksum=hashlib.sha256(b"model").hexdigest(),
        runtime={"provider": "mock", "device": "cpu", "input_width": 64, "input_height": 64},
        rules=[],
    )


def _encode_frame(payload: bytes) -> bytes:
    return struct.pack("!I", len(payload)) + payload


async def _read_frame(reader) -> bytes:
    header = await reader.readexactly(4)
    (length,) = struct.unpack("!I", header)
    return await reader.readexactly(length)


async def _start_fake_server(socket_path: Path, handler) -> asyncio.Server:
    return await asyncio.start_unix_server(handler, path=str(socket_path))


async def _stop_fake_server(server: asyncio.Server) -> None:
    server.close()
    await server.wait_closed()


def _valid_response_payload(
    request_id="req-1", attempt_generation=1, accepted=True, error_code=None
):
    return {
        "request_id": request_id,
        "inspection_id": "inspection-1",
        "contract_version": "1.0",
        "model_id": "version-1",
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
        "inference_time_ms": 5.0,
        "runtime_latency_ms": 12.0,
        "rule_evaluation": {"decision": "PASS", "results": []},
        "lineage": {"checksum": hashlib.sha256(b"model").hexdigest()},
        "attempt_generation": attempt_generation,
        "accepted": accepted,
        "error_code": error_code,
    }


def test_runtime_client_maps_valid_ipc_response(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        received = {}

        async def handler(reader, writer):
            frame = await _read_frame(reader)
            received["request"] = IPCInferenceRequest.model_validate_json(frame)
            payload = _valid_response_payload(
                request_id=received["request"].request_id, attempt_generation=3
            )
            payload["lineage"] = {"checksum": hashlib.sha256(b"model").hexdigest()}
            writer.write(_encode_frame(json.dumps(payload).encode()))
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            response = await client.infer(
                _runtime_request(),
                image_bytes=PNG_1X1,
                model_bytes=b"model",
                attempt_generation=3,
                deadline_seconds=5.0,
            )
            assert received["request"].attempt_generation == 3
            assert received["request"].deadline_ms is not None
            assert isinstance(response, RuntimeInferenceResponse)
            assert response.inspection_id == "inspection-1"
            assert response.model_version_id == "version-1"
            assert response.model_version == "v1"
            assert response.rule_evaluation.decision.value == "PASS"
            assert len(response.detections) == 1
            assert response.detections[0].class_name == "cap"
            assert response.inference_latency_ms == 5.0
            assert response.runtime_latency_ms == 12.0
            assert response.lineage["checksum"] == hashlib.sha256(b"model").hexdigest()
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_timeout_is_retryable(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(reader, writer):
            # Accept the connection but never reply, so the read times out.
            try:
                await _read_frame(reader)
                await reader.read(1)
            finally:
                writer.close()
                await writer.wait_closed()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(
                    _runtime_request(),
                    image_bytes=PNG_1X1,
                    model_bytes=b"model",
                    deadline_seconds=0.05,
                )
            assert exc.value.code == IPCErrorCodes.RUNTIME_TIMEOUT
            assert exc.value.retryable is True
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_malformed_response_is_contract_invalid(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(reader, writer):
            await _read_frame(reader)
            writer.write(_encode_frame(b"{not valid json"))
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(
                    _runtime_request(),
                    image_bytes=PNG_1X1,
                    model_bytes=b"model",
                )
            assert exc.value.code == IPCErrorCodes.CONTRACT_INVALID
            assert exc.value.retryable is False
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_unavailable_is_retryable_rollback(tmp_path):
    socket_path = tmp_path / "missing.sock"
    client = PersistentRuntimeClient(socket_path=str(socket_path))
    with pytest.raises(RuntimeContractError) as exc:
        asyncio.run(
            client.infer(
                _runtime_request(),
                image_bytes=PNG_1X1,
                model_bytes=b"model",
            )
        )
    assert exc.value.code == IPCErrorCodes.RUNTIME_UNAVAILABLE
    assert exc.value.retryable is True


def test_runtime_client_rejects_socket_in_public_directory(tmp_path):
    tmp_path.chmod(0o755)
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(_reader, writer):
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(_runtime_request(), image_bytes=PNG_1X1, model_bytes=b"model")
            assert exc.value.code == IPCErrorCodes.UNAUTHORIZED
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_server_error_maps_classified_code(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(reader, writer):
            request = IPCInferenceRequest.model_validate_json(await _read_frame(reader))
            payload = _valid_response_payload(
                request_id=request.request_id, attempt_generation=request.attempt_generation
            )
            payload["accepted"] = False
            payload["error_code"] = IPCErrorCodes.ARTIFACT_INVALID
            payload["error_message"] = "checksum mismatch"
            writer.write(_encode_frame(json.dumps(payload).encode()))
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(
                    _runtime_request(),
                    image_bytes=PNG_1X1,
                    model_bytes=b"model",
                )
            assert exc.value.code == IPCErrorCodes.ARTIFACT_INVALID
            assert exc.value.retryable is False
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_overload_is_retryable_with_new_attempt(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(reader, writer):
            request = IPCInferenceRequest.model_validate_json(await _read_frame(reader))
            payload = _valid_response_payload(
                request_id=request.request_id,
                attempt_generation=request.attempt_generation,
                accepted=False,
                error_code=IPCErrorCodes.OVERLOAD,
            )
            writer.write(_encode_frame(json.dumps(payload).encode()))
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(_runtime_request(), image_bytes=PNG_1X1, model_bytes=b"model")
            assert exc.value.code == IPCErrorCodes.OVERLOAD
            assert exc.value.retryable is True
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_rejects_unknown_error_code(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(reader, writer):
            request = IPCInferenceRequest.model_validate_json(await _read_frame(reader))
            payload = _valid_response_payload(
                request_id=request.request_id,
                attempt_generation=request.attempt_generation,
                accepted=False,
                error_code="NOT_A_RUNTIME_CODE",
            )
            writer.write(_encode_frame(json.dumps(payload).encode()))
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(_runtime_request(), image_bytes=PNG_1X1, model_bytes=b"model")
            assert exc.value.code == IPCErrorCodes.CONTRACT_INVALID
            assert exc.value.retryable is False
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_generation_mismatch_is_fenced(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(reader, writer):
            request = IPCInferenceRequest.model_validate_json(await _read_frame(reader))
            # Respond with a different generation than the request sent.
            writer.write(
                _encode_frame(
                    json.dumps(
                        _valid_response_payload(
                            request_id=request.request_id, attempt_generation=99
                        )
                    ).encode()
                )
            )
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(
                    _runtime_request(),
                    image_bytes=PNG_1X1,
                    model_bytes=b"model",
                    attempt_generation=3,
                )
            assert exc.value.code == IPCErrorCodes.ATTEMPT_FENCED
            assert exc.value.retryable is False
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_rejects_response_for_another_request(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(reader, writer):
            await _read_frame(reader)
            writer.write(_encode_frame(json.dumps(_valid_response_payload()).encode()))
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(_runtime_request(), image_bytes=PNG_1X1, model_bytes=b"model")
            assert exc.value.code == IPCErrorCodes.ATTEMPT_FENCED
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_rejects_success_missing_rule_evaluation(tmp_path):
    socket_path = tmp_path / "runtime.sock"

    async def run():
        async def handler(reader, writer):
            request = IPCInferenceRequest.model_validate_json(await _read_frame(reader))
            payload = _valid_response_payload(
                request_id=request.request_id,
                attempt_generation=request.attempt_generation,
            )
            del payload["rule_evaluation"]
            writer.write(_encode_frame(json.dumps(payload).encode()))
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(_runtime_request(), image_bytes=PNG_1X1, model_bytes=b"model")
            assert exc.value.code == IPCErrorCodes.CONTRACT_INVALID
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_runtime_client_uses_operator_selected_device(tmp_path, monkeypatch):
    socket_path = tmp_path / "runtime.sock"
    monkeypatch.setattr(settings, "CRYSTAL_PERSISTENT_RUNTIME_DEVICE", "cuda:0")

    async def run():
        received = {}

        async def handler(reader, writer):
            request = IPCInferenceRequest.model_validate_json(await _read_frame(reader))
            received["device"] = request.device
            payload = _valid_response_payload(
                request_id=request.request_id,
                attempt_generation=request.attempt_generation,
                accepted=False,
                error_code=IPCErrorCodes.PROVIDER_DEVICE_UNSUPPORTED,
            )
            writer.write(_encode_frame(json.dumps(payload).encode()))
            await writer.drain()
            writer.close()

        server = await _start_fake_server(socket_path, handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket_path))
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(_runtime_request(), image_bytes=PNG_1X1, model_bytes=b"model")
            assert received["device"] == "cuda:0"
            assert exc.value.code == IPCErrorCodes.PROVIDER_DEVICE_UNSUPPORTED
        finally:
            await _stop_fake_server(server)

    asyncio.run(run())


def test_persistent_mode_does_not_enable_mock_inference(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "CRYSTAL_ALLOW_MOCK_INFERENCE", False)
    with pytest.raises(RuntimeContractError) as exc:
        _validated_runtime_metadata(
            {"provider": "mock"},
            PersistentRuntimeClient(socket_path=str(tmp_path / "unused-runtime.sock")),
        )
    assert exc.value.code == "MOCK_INFERENCE_DISABLED"


def test_subprocess_client_accepts_attempt_and_deadline_kwargs():
    # The subprocess rollback adapter accepts fencing arguments for signature
    # compatibility; it is single-shot and does not use them for transport.
    async def run():
        client = SubprocessRuntimeClient(command=["python", "-c", "import sys; sys.exit(0)"])
        with pytest.raises(RuntimeContractError):
            await client.infer(
                _runtime_request(),
                image_bytes=PNG_1X1,
                model_bytes=b"model",
                attempt_generation=1,
                deadline_seconds=0.05,
            )

    asyncio.run(run())


def test_subprocess_client_respects_shorter_request_deadline():
    async def run():
        client = SubprocessRuntimeClient(
            command=["python", "-c", "import time; time.sleep(0.2)"],
            timeout_seconds=1.0,
        )
        with pytest.raises(RuntimeContractError) as exc:
            await client.infer(
                _runtime_request(),
                image_bytes=PNG_1X1,
                model_bytes=b"model",
                deadline_seconds=0.01,
            )
        assert exc.value.code == IPCErrorCodes.RUNTIME_TIMEOUT

    asyncio.run(run())
