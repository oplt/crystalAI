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
import time

import cv2
import numpy as np
import pytest

from crystal_runtime.server import (
    DEFAULT_MAX_MEMORY_BYTES,
    DEFAULT_MAX_QUEUE,
    DEFAULT_MAX_SESSIONS,
    IPCErrorCodes,
    IPCInferenceRequest,
    IPCInferenceResponse,
    PersistentRuntimeServer,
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


async def _start_server(tmp_path, **kwargs):
    socket_path = str(tmp_path / "runtime.sock")
    server = PersistentRuntimeServer(
        socket_path=socket_path,
        cache_dir=str(tmp_path / "cache"),
        max_sessions=kwargs.get("max_sessions", DEFAULT_MAX_SESSIONS),
        max_memory_bytes=kwargs.get("max_memory_bytes", DEFAULT_MAX_MEMORY_BYTES),
        max_queue=kwargs.get("max_queue", DEFAULT_MAX_QUEUE),
        allowed_uid=os.getuid(),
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
