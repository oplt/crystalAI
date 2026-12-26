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
import time

import pytest

from backend.modules.crystal.inspections.runtime import (
    IPCErrorCodes,
    IPCInferenceRequest,
    IPCInferenceResponse,
    PersistentRuntimeClient,
    RuntimeContractError,
    RuntimeInferenceRequest,
    RuntimeInferenceResponse,
    SubprocessRuntimeClient,
)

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


async def _start_fake_server(handler):
    server = await asyncio.start_unix_server(handler, path=None)
    socket = server.sockets[0]
    socket_path = None
    return server, socket


async def _start_fake_server_at(socket_path, handler):
    if os_path_exists(socket_path):
        os_unlink(socket_path)
    server = await asyncio.start_unix_server(handler, path=socket_path)
    return server


def _os_path_exists(path):
    import os

    return os.path.exists(path)


def _os_unlink(path):
    import os

    os.unlink(path)


def _valid_response_payload(request_id="req-1", attempt_generation=1, accepted=True, error_code=None):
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
        "attempt_generation": attempt_generation,
        "accepted": accepted,
        "error_code": error_code,
    }


def test_runtime_client_maps_valid_ipc_response():
    async def run():
        received = {}

        async def handler(reader, writer):
            frame = await _read_frame(reader)
            received["request"] = json.loads(frame)
            writer.write(_encode_frame(json.dumps(_valid_response_payload()).encode()))
            await writer.drain()
            writer.close()

        server, socket = await _start_fake_server(handler)
        try:
            client = PersistentRuntimeClient(socket_path=str(socket.getsockname()[1]) if False else _socket_path(server))
            # fall back: use the first bound socket path via a temp path below
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def _socket_path(server):
    import tempfile, os

    path = os.path.join(tempfile.gettempdir(), f"crystal-fake-{os.getpid()}.sock")
    return path


def test_runtime_client_maps_valid_response():
    socket_path = _socket_path(None)

    async def run():
        async def handler(reader, writer):
            frame = await _read_frame(reader)
            request = json.loads(frame)
            assert request["attempt_generation"] == 3
            assert request["deadline_ms"] is not None
            writer.write(_encode_frame(json.dumps(_valid_response_payload(attempt_generation=3)).encode()))
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(handler, path=socket_path)
        try:
            client = PersistentRuntimeClient(socket_path=socket_path)
            response = await client.infer(
                _runtime_request(),
                image_bytes=PNG_1X1,
                model_bytes=b"model",
                attempt_generation=3,
                deadline_seconds=5.0,
            )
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
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_runtime_client_timeout_is_retryable():
    socket_path = _socket_path(None)

    async def run():
        async def handler(reader, writer):
            # Accept the connection but never reply, so the read times out.
            await asyncio.sleep(10)

        server = await asyncio.start_unix_server(handler, path=socket_path)
        try:
            client = PersistentRuntimeClient(socket_path=socket_path)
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
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_runtime_client_malformed_response_is_contract_invalid():
    socket_path = _socket_path(None)

    async def run():
        async def handler(reader, writer):
            await _read_frame(reader)
            writer.write(_encode_frame(b"{not valid json"))
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(handler, path=socket_path)
        try:
            client = PersistentRuntimeClient(socket_path=socket_path)
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(
                    _runtime_request(),
                    image_bytes=PNG_1X1,
                    model_bytes=b"model",
                )
            assert exc.value.code == IPCErrorCodes.CONTRACT_INVALID
            assert exc.value.retryable is False
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_runtime_client_unavailable_is_retryable_rollback():
    client = PersistentRuntimeClient(socket_path="/tmp/does-not-exist-crystal-runtime.sock")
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


def test_runtime_client_server_error_maps_classified_code():
    socket_path = _socket_path(None)

    async def run():
        async def handler(reader, writer):
            await _read_frame(reader)
            payload = _valid_response_payload()
            payload["accepted"] = False
            payload["error_code"] = IPCErrorCodes.ARTIFACT_INVALID
            payload["error_message"] = "checksum mismatch"
            writer.write(_encode_frame(json.dumps(payload).encode()))
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(handler, path=socket_path)
        try:
            client = PersistentRuntimeClient(socket_path=socket_path)
            with pytest.raises(RuntimeContractError) as exc:
                await client.infer(
                    _runtime_request(),
                    image_bytes=PNG_1X1,
                    model_bytes=b"model",
                )
            assert exc.value.code == IPCErrorCodes.ARTIFACT_INVALID
            assert exc.value.retryable is False
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_runtime_client_generation_mismatch_is_fenced():
    socket_path = _socket_path(None)

    async def run():
        async def handler(reader, writer):
            await _read_frame(reader)
            # Respond with a different generation than the request sent.
            writer.write(
                _encode_frame(
                    json.dumps(
                        _valid_response_payload(attempt_generation=99)
                    ).encode()
                )
            )
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(handler, path=socket_path)
        try:
            client = PersistentRuntimeClient(socket_path=socket_path)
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
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_subprocess_client_accepts_attempt_and_deadline_kwargs():
    # The subprocess rollback adapter accepts fencing arguments for signature
    # compatibility; it is single-shot and does not use them for transport.
    async def run():
        client = SubprocessRuntimeClient(
            command=["python", "-c", "import sys; sys.exit(0)"]
        )
        with pytest.raises(RuntimeContractError):
            await client.infer(
                _runtime_request(),
                image_bytes=PNG_1X1,
                model_bytes=b"model",
                attempt_generation=1,
                deadline_seconds=0.05,
            )

    asyncio.run(run())


def _socket_path(_unused):
    import tempfile
    import os

    return os.path.join(tempfile.gettempdir(), f"crystal-fake-{os.getpid()}-{time.time_ns()}.sock")
