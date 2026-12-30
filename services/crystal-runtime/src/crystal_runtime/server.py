"""Persistent local IPC inference server for Crystal.

A supervised, isolated runtime that serves versioned inference requests over a
restricted Unix-domain socket. Sessions are cached by immutable artifact
checksum + model identity + provider/device/options. The one-shot CLI remains
the rollback path and is used when this server is disabled or unavailable.

This module imports only the Crystal runtime package and the standard library;
it deliberately does not import FastAPI, SQLAlchemy, or the application worker.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import os
import socket
import stat
import struct
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np
import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import (
    Detection,
    ImageFrame,
)
from crystal_runtime.exceptions import (
    CrystalRuntimeError,
    InferenceError,
    ProviderUnavailableError,
    UnsupportedModelFormatError,
)
from crystal_runtime.inference import MockInferenceProvider, OnnxObjectDetectionProvider
from crystal_runtime.logging import configure_logging
from crystal_runtime.postprocessing.detection import postprocess_detections
from crystal_runtime.preprocessing.opencv import preprocess_image
from crystal_runtime.rules.base import InspectionRuleConfig
from crystal_runtime.rules.evaluator import RuleEvaluator

logger = structlog.get_logger(__name__)

MAX_FRAME_BYTES = 64 * 1024 * 1024
FRAME_HEADER = "!I"  # 4-byte big-endian payload length
IPC_CONTRACT_VERSION = "1.0"
DEFAULT_SOCKET_PATH = str(
    Path(tempfile.gettempdir()) / f"crystal-runtime-{os.getuid()}" / "runtime.sock"
)
DEFAULT_CACHE_DIR = str(Path(tempfile.gettempdir()) / f"crystal-runtime-{os.getuid()}" / "cache")
DEFAULT_MAX_SESSIONS = 8
DEFAULT_MAX_MEMORY_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
DEFAULT_MAX_QUEUE = 64
MAX_GENERATION_RECORDS = 100_000
GENERATION_TTL_SECONDS = 3600
SESSION_OVERHEAD_BYTES = 4 * 1024 * 1024
_PEER_CRED_SIZE = struct.calcsize("3i")

_SESSION_OPTION_KEYS = (
    "task",
    "signature",
    "model_checksum",
    "input_width",
    "input_height",
    "input_name",
    "output_name",
    "output_format",
    "output_layout",
    "class_names",
    "normalized_boxes",
    "resize_strategy",
    "mean",
    "std",
    "onnx_intra_op_threads",
    "onnx_inter_op_threads",
)


class IPCErrorCodes:
    OVERLOAD = "OVERLOAD"
    UNAUTHORIZED = "UNAUTHORIZED"
    INVALID_REQUEST = "INVALID_REQUEST"
    STALE_ATTEMPT = "STALE_ATTEMPT"
    ARTIFACT_INVALID = "ARTIFACT_INVALID"
    SESSION_LOAD_FAILED = "SESSION_LOAD_FAILED"
    PROVIDER_DEVICE_UNSUPPORTED = "PROVIDER_DEVICE_UNSUPPORTED"
    RUNTIME_TIMEOUT = "RUNTIME_TIMEOUT"
    INFERENCE_FAILED = "INFERENCE_FAILED"
    CONTRACT_INVALID = "CONTRACT_INVALID"


_IPC_ERROR_CODES = {value for name, value in vars(IPCErrorCodes).items() if name.isupper()}


class IPCInferenceRequest(BaseModel):
    """Versioned inference request carried over the local IPC channel."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    inspection_id: str = Field(min_length=1)
    contract_version: Literal["1.0"] = "1.0"
    model_version_id: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    model_id: str | None = None
    model_checksum: str = Field(min_length=1)
    image_checksum: str = Field(min_length=1)
    image_bytes: str
    model_bytes: str | None = None
    provider: Literal["mock", "onnx"] = "mock"
    device: str = "cpu"
    options: dict[str, Any] = Field(default_factory=dict)
    rules: list[dict[str, Any]] = Field(default_factory=list)
    stage_manifest: dict[str, Any] | None = None
    stage_artifacts: dict[str, str] | None = None
    attempt_generation: int = Field(ge=0, default=0)
    deadline_ms: float | None = None
    workspace: str | None = None


class IPCInferenceResponse(BaseModel):
    """Versioned inference response carried over the local IPC channel."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    inspection_id: str
    contract_version: str = IPC_CONTRACT_VERSION
    model_id: str | None = None
    model_version_id: str = ""
    model_version: str = ""
    detections: list[dict[str, Any]] = Field(default_factory=list)
    inference_time_ms: float = Field(default=0.0, ge=0)
    runtime_latency_ms: float = Field(default=0.0, ge=0)
    session_wait_ms: float = Field(default=0.0, ge=0)
    inference_queue_ms: float = Field(default=0.0, ge=0)
    rule_evaluation: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    error_code: str | None = None
    stage_results: list[dict[str, Any]] = Field(default_factory=list)
    lineage: dict[str, Any] = Field(default_factory=dict)
    attempt_generation: int = Field(ge=0, default=0)
    accepted: bool = True


class _CachedSession:
    """A loaded inference session tracked by the bounded session cache."""

    def __init__(
        self,
        key: str,
        provider: Any,
        metadata: ModelMetadata,
        size_bytes: int,
    ) -> None:
        self.key = key
        self.provider = provider
        self.metadata = metadata
        self.size_bytes = size_bytes
        self.refs = 0
        self.last_accessed = time.monotonic()
        self.inference_lock = threading.Lock()

    def close(self) -> None:
        try:
            self.provider.close()
        except Exception:  # pragma: no cover - defensive resource release
            logger.warning("session_close_failed", key=self.key)


class _SessionCache:
    """Bounded, coalescing, reference-counted inference session cache.

    Cache identity is the immutable artifact checksum + model identity +
    provider/device/normalized session options. Concurrent misses for the same
    key coalesce into a single load. In-use sessions are never evicted.
    """

    def __init__(
        self,
        *,
        max_sessions: int,
        max_memory_bytes: int,
        max_pending_loads: int,
    ) -> None:
        self._max_sessions = max_sessions
        self._max_memory_bytes = max_memory_bytes
        self._max_pending_loads = max_pending_loads
        self._pending_loads: set[asyncio.Task] = set()
        self._sessions: dict[str, _CachedSession] = {}
        self._lock = asyncio.Lock()
        self._load_lock = asyncio.Lock()
        self._total_bytes = 0

    def _size_for(self, model_bytes: bytes | None, provider: str) -> int:
        base = len(model_bytes or b"")
        if provider == "mock":
            base = max(base, 256 * 1024)
        return base + SESSION_OVERHEAD_BYTES

    @property
    def pending_loads(self) -> int:
        return len(self._pending_loads)

    def _session_options_key(self, options: dict[str, Any]) -> tuple[tuple[str, str], ...]:
        normalized: list[tuple[str, str]] = []
        for key in _SESSION_OPTION_KEYS:
            if key in options:
                normalized.append(
                    (key, json.dumps(options[key], sort_keys=True, separators=(",", ":")))
                )
        return tuple(normalized)

    def cache_key(self, request: IPCInferenceRequest) -> str:
        material = [
            request.workspace or "",
            request.model_id,
            request.model_version_id,
            request.model_version,
            request.model_checksum,
            request.provider,
            request.device,
            self._session_options_key(request.options),
        ]
        return hashlib.sha256(
            json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    async def get_or_load(
        self,
        key: str,
        size_bytes: int,
        loader: Any,
    ) -> _CachedSession:
        async with self._lock:
            entry = self._sessions.get(key)
            if entry is not None:
                entry.refs += 1
                entry.last_accessed = time.monotonic()
                return entry
        if len(self._pending_loads) >= self._max_pending_loads:
            raise CrystalRuntimeError(IPCErrorCodes.OVERLOAD, "Session load queue is full.")
        task = asyncio.create_task(self._load_and_publish(key, size_bytes, loader))
        self._pending_loads.add(task)
        task.add_done_callback(self._pending_loads.discard)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # The load continues under its admission lock after the caller's
            # deadline. Release its reference when it eventually completes.
            def release_after_load(done: asyncio.Task) -> None:
                if not done.cancelled() and done.exception() is None:
                    asyncio.create_task(self.release(key))

            task.add_done_callback(release_after_load)
            raise

    async def _load_and_publish(self, key: str, size_bytes: int, loader: Any) -> _CachedSession:
        async with self._load_lock:
            async with self._lock:
                entry = self._sessions.get(key)
                if entry is not None:
                    entry.refs += 1
                    entry.last_accessed = time.monotonic()
                    return entry
                # Admission precedes allocation; active sessions stay pinned.
                self._admit_locked(size_bytes)
            entry = await loader()
            async with self._lock:
                entry.refs = 1
                entry.last_accessed = time.monotonic()
                self._sessions[key] = entry
                self._total_bytes += entry.size_bytes
            return entry

    async def release(self, key: str) -> None:
        async with self._lock:
            entry = self._sessions.get(key)
            if entry is None:
                return
            entry.refs = max(0, entry.refs - 1)
            if entry.refs == 0:
                await self._evict_locked()

    def _admit_locked(self, size_bytes: int) -> None:
        while self._sessions and (
            self._total_bytes + size_bytes > self._max_memory_bytes
            or len(self._sessions) >= self._max_sessions
        ):
            victim_key = min(
                (key for key, entry in self._sessions.items() if entry.refs == 0),
                key=lambda key: self._sessions[key].last_accessed,
                default=None,
            )
            if victim_key is None:
                break
            victim = self._sessions.pop(victim_key)
            self._total_bytes -= victim.size_bytes
            victim.close()
            logger.info("session_evicted", key=victim_key, bytes=victim.size_bytes)
        if (
            size_bytes > self._max_memory_bytes - self._total_bytes
            or len(self._sessions) >= self._max_sessions
        ):
            raise CrystalRuntimeError(
                IPCErrorCodes.SESSION_LOAD_FAILED,
                "Session cache capacity is exhausted.",
            )

    async def _evict_locked(self) -> None:
        while (
            len(self._sessions) > self._max_sessions or self._total_bytes > self._max_memory_bytes
        ):
            victim = None
            victim_key = None
            for candidate_key, candidate in self._sessions.items():
                if candidate.refs > 0:
                    continue
                if victim is None or candidate.last_accessed < victim.last_accessed:
                    victim = candidate
                    victim_key = candidate_key
            if victim is None:
                return
            assert victim_key is not None
            del self._sessions[victim_key]
            self._total_bytes -= victim.size_bytes
            victim.close()
            logger.info("session_evicted", key=victim_key, bytes=victim.size_bytes)

    async def close_all(self) -> None:
        async with self._lock:
            for key, entry in list(self._sessions.items()):
                del self._sessions[key]
                self._total_bytes -= entry.size_bytes
                entry.close()
            self._total_bytes = 0


def _decode_base64(value: str, field: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CrystalRuntimeError(
            IPCErrorCodes.ARTIFACT_INVALID,
            f"{field} is not valid base64.",
        ) from exc


def _install_artifact(model_bytes: bytes, model_checksum: str, cache_dir: Path) -> Path:
    actual = hashlib.sha256(model_bytes).hexdigest()
    if actual != model_checksum:
        raise CrystalRuntimeError(
            IPCErrorCodes.ARTIFACT_INVALID,
            "Model artifact checksum does not match the expected checksum.",
        )
    cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache_stat = cache_dir.lstat()
    if (
        cache_stat.st_uid != os.getuid()
        or not stat.S_ISDIR(cache_stat.st_mode)
        or stat.S_IMODE(cache_stat.st_mode) & 0o077
    ):
        raise CrystalRuntimeError(
            IPCErrorCodes.UNAUTHORIZED, "Artifact cache directory must be private and owned."
        )
    target = cache_dir / f"{model_checksum}.onnx"
    fd, tmp_path = tempfile.mkstemp(dir=str(cache_dir), prefix=".install-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(model_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        os.chmod(target, 0o444)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return target


def _get_peer_credentials(sock: socket.socket) -> tuple[int, int, int] | None:
    try:
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _PEER_CRED_SIZE)
    except (OSError, AttributeError):
        return None
    if len(raw) != _PEER_CRED_SIZE:
        return None
    pid, uid, gid = struct.unpack("3i", raw)
    return pid, uid, gid


def _stable_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _build_metadata(options: dict[str, Any]) -> ModelMetadata:
    values: dict[str, Any] = {}
    scalar_keys = (
        "task",
        "signature",
        "model_checksum",
        "input_width",
        "input_height",
        "model_id",
        "model_version",
        "artifact_version_id",
        "input_name",
        "output_name",
        "class_names",
        "normalized_boxes",
    )
    for key in scalar_keys:
        if key in options:
            values[key] = options[key]
    enum_keys = (
        ("output_format", "yolo_v8"),
        ("output_layout", "auto"),
        ("resize_strategy", "letterbox"),
    )
    for key, default in enum_keys:
        if key in options:
            values[key] = options[key]
        else:
            values[key] = default
    if "mean" in options:
        values["mean"] = tuple(options["mean"])
    if "std" in options:
        values["std"] = tuple(options["std"])
    return ModelMetadata(**values)


def _decode_image(image_bytes: bytes) -> np.ndarray:
    array = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(array, cv2.IMREAD_COLOR)
    if image is None:
        raise CrystalRuntimeError(
            IPCErrorCodes.ARTIFACT_INVALID, "Image bytes could not be decoded."
        )
    return image


def _detection_dicts(detections: list[Detection]) -> list[dict[str, Any]]:
    return [
        {
            "class_id": d.class_id,
            "class_name": d.class_name,
            "label": d.label,
            "confidence": d.confidence,
            "bbox": [d.bbox.x1, d.bbox.y1, d.bbox.x2, d.bbox.y2],
            "mask": d.mask,
            "anomaly_score": d.anomaly_score,
            "heatmap": d.heatmap,
            "area_px": d.area_px,
            "measurements": d.measurements,
            "text": d.text,
            "text_confidence": d.text_confidence,
        }
        for d in detections
    ]


def _rule_dicts(rule_evaluation: Any) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for outcome in getattr(rule_evaluation, "results", []) or []:
        results.append(
            {
                "rule_type": getattr(outcome, "rule_type", None),
                "passed": bool(getattr(outcome, "passed", False)),
                "decision_on_fail": getattr(outcome, "decision_on_fail", "FAIL"),
                "message": getattr(outcome, "message", ""),
                "details": getattr(outcome, "details", {}) or {},
            }
        )
    decision = getattr(rule_evaluation, "decision", None)
    return {
        "decision": decision.value if hasattr(decision, "value") else str(decision),
        "results": results,
    }


class PersistentRuntimeServer:
    """Supervised persistent runtime serving inference over a Unix-domain socket."""

    def __init__(
        self,
        *,
        socket_path: str = DEFAULT_SOCKET_PATH,
        cache_dir: str = DEFAULT_CACHE_DIR,
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        max_memory_bytes: int = DEFAULT_MAX_MEMORY_BYTES,
        max_queue: int = DEFAULT_MAX_QUEUE,
        allowed_uid: int | None = None,
        log_level: str = "INFO",
        log_json: bool = True,
        runtime_config: RuntimeConfig | None = None,
    ) -> None:
        self.socket_path = Path(socket_path)
        self.cache_dir = Path(cache_dir)
        self._max_sessions = max_sessions
        self._max_memory_bytes = max_memory_bytes
        self._max_queue = max_queue
        self._allowed_uid = os.getuid() if allowed_uid is None else allowed_uid
        self._log_level = log_level
        self._log_json = log_json
        self._runtime_config = runtime_config or RuntimeConfig(execution_profile="cpu")
        self._cache = _SessionCache(
            max_sessions=max_sessions,
            max_memory_bytes=max_memory_bytes,
            max_pending_loads=max_queue,
        )
        self._server: asyncio.AbstractServer | None = None
        self._in_flight = 0
        self._active_inferences: set[asyncio.Task] = set()
        self._in_flight_lock = asyncio.Lock()
        self._active_generation: dict[str, tuple[int, float]] = {}
        self._generation_lock = asyncio.Lock()
        self._started = False

    @property
    def in_flight(self) -> int:
        return self._in_flight

    async def start(self) -> None:
        if self._started:
            return
        configure_logging(level=self._log_level, json_logs=self._log_json)
        self.socket_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = self.socket_path.parent.lstat()
        if (
            parent.st_uid != self._allowed_uid
            or not stat.S_ISDIR(parent.st_mode)
            or stat.S_IMODE(parent.st_mode) & 0o077
        ):
            raise CrystalRuntimeError(
                IPCErrorCodes.UNAUTHORIZED, "Socket directory must be private and owned."
            )
        if os.path.lexists(self.socket_path):
            existing = self.socket_path.lstat()
            if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.getuid():
                raise CrystalRuntimeError(
                    IPCErrorCodes.UNAUTHORIZED, "Refusing to replace an unowned or non-socket path."
                )
            self.socket_path.unlink()
        self._server = await asyncio.start_unix_server(
            self._handle_connection,
            path=str(self.socket_path),
        )
        try:
            os.chmod(self.socket_path, 0o600)
        except OSError:  # pragma: no cover - platform-dependent
            pass
        self._started = True
        logger.info(
            "persistent_runtime_started",
            socket=str(self.socket_path),
            max_sessions=self._max_sessions,
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        await self._cache.close_all()
        try:
            if self.socket_path.exists():
                self.socket_path.unlink()
        except OSError:
            pass
        self._started = False
        logger.info("persistent_runtime_stopped")

    async def _credential_allowed(self, peer: socket.socket) -> bool:
        creds = _get_peer_credentials(peer)
        if creds is None:
            return False
        _pid, uid, _gid = creds
        return uid == self._allowed_uid

    async def _handle_connection(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        peer = writer.get_extra_info("socket")
        if peer is None or not await self._credential_allowed(peer):
            try:
                writer.write(
                    _encode_frame(
                        _error_response(
                            "unauthorized", IPCErrorCodes.UNAUTHORIZED, "Peer credentials rejected."
                        ).encode()
                    )
                )
                await writer.drain()
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except (ConnectionResetError, OSError):
                    pass
            return
        try:
            while True:
                frame = await _read_exact_frame(reader)
                if frame is None:
                    break
                try:
                    request = IPCInferenceRequest.model_validate_json(frame)
                except (ValidationError, ValueError) as exc:
                    response = _error_response("unknown", IPCErrorCodes.INVALID_REQUEST, str(exc))
                    await _write_response(writer, response)
                    continue
                response = await self._handle_request(request)
                await _write_response(writer, response)
        except (ConnectionResetError, BrokenPipeError, asyncio.IncompleteReadError, OSError):
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except (ConnectionResetError, OSError):
                pass

    async def _handle_request(self, request: IPCInferenceRequest) -> IPCInferenceResponse:
        if request.contract_version != IPC_CONTRACT_VERSION:
            return _error_response(
                request.request_id,
                IPCErrorCodes.INVALID_REQUEST,
                f"Unsupported contract version {request.contract_version}.",
                inspection_id=request.inspection_id,
                attempt_generation=request.attempt_generation,
            )
        async with self._in_flight_lock:
            if (
                self._in_flight + self._cache.pending_loads + len(self._active_inferences)
                >= self._max_queue
            ):
                return _error_response(
                    request.request_id,
                    IPCErrorCodes.OVERLOAD,
                    "Runtime queue is full.",
                    inspection_id=request.inspection_id,
                    attempt_generation=request.attempt_generation,
                )
            self._in_flight += 1
        try:
            deadline_ms = request.deadline_ms
            if deadline_ms is not None and deadline_ms <= time.time() * 1000.0:
                return _error_response(
                    request.request_id,
                    IPCErrorCodes.RUNTIME_TIMEOUT,
                    "Request deadline already expired.",
                    inspection_id=request.inspection_id,
                    attempt_generation=request.attempt_generation,
                )
            async with self._generation_lock:
                now = time.monotonic()
                if (
                    request.inspection_id not in self._active_generation
                    and len(self._active_generation) >= MAX_GENERATION_RECORDS
                ):
                    self._active_generation = {
                        key: value
                        for key, value in self._active_generation.items()
                        if now - value[1] < GENERATION_TTL_SECONDS
                    }
                    if len(self._active_generation) >= MAX_GENERATION_RECORDS:
                        return _error_response(
                            request.request_id,
                            IPCErrorCodes.OVERLOAD,
                            "Attempt generation table is full.",
                            inspection_id=request.inspection_id,
                            attempt_generation=request.attempt_generation,
                        )
                current = self._active_generation.get(request.inspection_id)
                if current is not None and request.attempt_generation < current[0]:
                    return _error_response(
                        request.request_id,
                        IPCErrorCodes.STALE_ATTEMPT,
                        "Attempt superseded by a newer generation.",
                        inspection_id=request.inspection_id,
                        attempt_generation=request.attempt_generation,
                        accepted=False,
                    )
                self._active_generation[request.inspection_id] = (
                    request.attempt_generation,
                    now,
                )
            if deadline_ms is not None:
                remaining = (deadline_ms - time.time() * 1000.0) / 1000.0
                return await asyncio.wait_for(
                    self._run_inference(request),
                    timeout=max(0.0, remaining),
                )
            return await self._run_inference(request)
        except TimeoutError:
            return _error_response(
                request.request_id,
                IPCErrorCodes.RUNTIME_TIMEOUT,
                "Inference deadline exceeded.",
                inspection_id=request.inspection_id,
                attempt_generation=request.attempt_generation,
            )
        except CrystalRuntimeError as exc:
            if isinstance(exc, ProviderUnavailableError):
                code, message = IPCErrorCodes.PROVIDER_DEVICE_UNSUPPORTED, str(exc)
            elif isinstance(exc, UnsupportedModelFormatError):
                code, message = IPCErrorCodes.ARTIFACT_INVALID, str(exc)
            elif isinstance(exc, InferenceError):
                code, message = IPCErrorCodes.SESSION_LOAD_FAILED, str(exc)
            elif len(exc.args) >= 2 and exc.args[0] in _IPC_ERROR_CODES:
                code, message = exc.args[0], str(exc.args[1])
            else:
                code, message = IPCErrorCodes.INFERENCE_FAILED, str(exc)
            return _error_response(
                request.request_id,
                code,
                message,
                inspection_id=request.inspection_id,
                attempt_generation=request.attempt_generation,
            )
        except (ValidationError, ValueError, TypeError) as exc:
            return _error_response(
                request.request_id,
                IPCErrorCodes.INVALID_REQUEST,
                f"Invalid inference options: {exc}",
                inspection_id=request.inspection_id,
                attempt_generation=request.attempt_generation,
            )
        except Exception:  # pragma: no cover - keep a request from killing the server
            logger.exception("inference_handler_failed", request_id=request.request_id)
            return _error_response(
                request.request_id,
                IPCErrorCodes.INFERENCE_FAILED,
                "Inference handler failed.",
                inspection_id=request.inspection_id,
                attempt_generation=request.attempt_generation,
            )
        finally:
            # Attempt generations are kept as a high-water mark per inspection so
            # a stale generation can never be accepted after a newer one has been
            # seen. Durable claim/result recovery remains in the worker.
            async with self._in_flight_lock:
                self._in_flight = max(0, self._in_flight - 1)

    async def _run_inference(self, request: IPCInferenceRequest) -> IPCInferenceResponse:
        started = time.perf_counter()
        if request.stage_manifest is not None or request.stage_artifacts:
            raise CrystalRuntimeError(
                IPCErrorCodes.INVALID_REQUEST,
                "Persistent inference does not support stage manifests; use the one-shot runtime.",
            )
        image_bytes = _decode_base64(request.image_bytes, "image_bytes")
        if hashlib.sha256(image_bytes).hexdigest() != request.image_checksum:
            raise CrystalRuntimeError(
                IPCErrorCodes.ARTIFACT_INVALID,
                "Image checksum does not match the expected checksum.",
            )
        image_array = _decode_image(image_bytes)
        frame = ImageFrame(
            source="ipc",
            image=image_array,
            width=int(image_array.shape[1]),
            height=int(image_array.shape[0]),
            channels=int(image_array.shape[2]),
        )

        model_bytes = (
            _decode_base64(request.model_bytes, "model_bytes") if request.model_bytes else None
        )
        if (
            model_bytes is not None
            and hashlib.sha256(model_bytes).hexdigest() != request.model_checksum
        ):
            raise CrystalRuntimeError(
                IPCErrorCodes.ARTIFACT_INVALID,
                "Model artifact checksum does not match the expected checksum.",
            )

        metadata = _build_metadata(request.options)
        metadata.model_id = request.model_id or request.model_version_id
        metadata.model_version = request.model_version
        metadata.artifact_version_id = request.model_version_id
        metadata.model_checksum = request.model_checksum
        cache_key = self._cache.cache_key(request)
        size_bytes = self._cache._size_for(model_bytes, request.provider)

        async def load_session() -> _CachedSession:
            if request.provider == "onnx":
                if request.device == "cpu":
                    config = self._runtime_config.model_copy(
                        update={"execution_profile": "cpu", "gpu_cpu_fallback_policy": "disabled"}
                    )
                elif (
                    self._runtime_config.execution_profile == "gpu"
                    and request.device == f"cuda:{self._runtime_config.gpu_device_id}"
                ):
                    config = self._runtime_config
                else:
                    raise CrystalRuntimeError(
                        IPCErrorCodes.PROVIDER_DEVICE_UNSUPPORTED,
                        "Requested device is not enabled on this runtime.",
                    )
                if model_bytes is None:
                    raise CrystalRuntimeError(
                        IPCErrorCodes.ARTIFACT_INVALID,
                        "An ONNX model artifact is required.",
                    )
                config = RuntimeConfig.model_validate(
                    {
                        **config.model_dump(),
                        "onnx_intra_op_threads": request.options.get("onnx_intra_op_threads", 1),
                        "onnx_inter_op_threads": request.options.get("onnx_inter_op_threads", 1),
                    }
                )

                def initialize_onnx() -> Any:
                    model_path = _install_artifact(
                        model_bytes, request.model_checksum, self.cache_dir
                    )
                    if metadata.task == "object_detection":
                        provider = OnnxObjectDetectionProvider(metadata=metadata, config=config)
                    else:
                        from crystal_runtime.providers.anomaly_segmentation import (
                            create_primary_task_provider,
                        )

                        if metadata.signature is None:
                            raise CrystalRuntimeError(
                                IPCErrorCodes.ARTIFACT_INVALID,
                                "Advanced primary tasks require a validated "
                                "signature and checksum.",
                            )
                        provider = create_primary_task_provider(
                            task=metadata.task,
                            model_path=model_path,
                            checksum=request.model_checksum,
                            model_version_id=request.model_version_id,
                            model_version=request.model_version,
                            signature=metadata.signature,
                            config=config,
                        )
                    try:
                        if metadata.task == "object_detection":
                            provider.load(str(model_path))
                    except BaseException:
                        provider.close()
                        raise
                    return provider

                provider = await asyncio.to_thread(initialize_onnx)
            else:
                if request.device != "cpu":
                    raise CrystalRuntimeError(
                        IPCErrorCodes.PROVIDER_DEVICE_UNSUPPORTED,
                        "Mock inference supports the CPU device only.",
                    )
                provider = MockInferenceProvider(metadata=metadata)
                provider.load("")
            return _CachedSession(cache_key, provider, metadata, size_bytes)

        session_wait_started = time.perf_counter()
        session = await self._cache.get_or_load(cache_key, size_bytes, load_session)
        session_wait_ms = (time.perf_counter() - session_wait_started) * 1000.0
        task = asyncio.create_task(
            asyncio.to_thread(
                self._evaluate_session, request, session, frame, started, session_wait_ms
            )
        )
        self._active_inferences.add(task)
        task.add_done_callback(self._active_inferences.discard)
        try:
            response = await asyncio.shield(task)
            async with self._generation_lock:
                if self._active_generation[request.inspection_id][0] != request.attempt_generation:
                    return _error_response(
                        request.request_id,
                        IPCErrorCodes.STALE_ATTEMPT,
                        "Attempt superseded during inference.",
                        inspection_id=request.inspection_id,
                        attempt_generation=request.attempt_generation,
                    )
            return response
        finally:
            if task.done():
                await self._cache.release(cache_key)
            else:
                # A cancelled wait cannot interrupt an ONNX call. Keep its
                # session pinned until the worker thread actually finishes.
                def release_after_completion(done: asyncio.Task) -> None:
                    if not done.cancelled():
                        done.exception()
                    asyncio.create_task(self._cache.release(cache_key))

                task.add_done_callback(release_after_completion)

    def _evaluate_session(
        self,
        request: IPCInferenceRequest,
        session: _CachedSession,
        frame: ImageFrame,
        started: float,
        session_wait_ms: float,
    ) -> IPCInferenceResponse:
        queue_started = time.perf_counter()
        with session.inference_lock:
            inference_queue_ms = (time.perf_counter() - queue_started) * 1000.0
            task_predict = getattr(session.provider, "predict_image", None)
            if callable(task_predict):
                detections, rule_candidates, inference_ms, task_runtime = task_predict(frame.image)
                inference_result = None
            else:
                preprocessed = preprocess_image(frame, session.metadata)
                inference_result = session.provider.predict(preprocessed.tensor)
                inference_ms = float(getattr(inference_result, "inference_time_ms", 0.0) or 0.0)
                detections = postprocess_detections(
                    inference_result=inference_result,
                    model_meta=session.metadata,
                    preprocess_meta=preprocessed.metadata,
                    confidence_threshold=float(request.options.get("confidence_threshold", 0.25)),
                    iou_threshold=float(request.options.get("iou_threshold", 0.45)),
                    max_detections=int(request.options.get("max_detections", 100) or 100),
                )
                rule_candidates = []
                task_runtime = {}
            rule_configs = [InspectionRuleConfig.model_validate(rule) for rule in request.rules]
            rule_candidates = (
                postprocess_detections(
                    inference_result=inference_result,
                    model_meta=session.metadata,
                    preprocess_meta=preprocessed.metadata,
                    confidence_threshold=0.0,
                    iou_threshold=float(request.options.get("iou_threshold", 0.45)),
                    max_detections=None,
                )
                if request.rules and inference_result is not None
                else (rule_candidates or detections)
            )
            rule_evaluation = RuleEvaluator(rule_configs).evaluate(rule_candidates)
            total_ms = (time.perf_counter() - started) * 1000.0
            return IPCInferenceResponse(
                request_id=request.request_id,
                inspection_id=request.inspection_id,
                model_id=session.metadata.model_id,
                model_version_id=request.model_version_id,
                model_version=request.model_version,
                detections=_detection_dicts(detections),
                inference_time_ms=round(inference_ms, 3),
                runtime_latency_ms=round(total_ms, 3),
                session_wait_ms=round(session_wait_ms, 3),
                inference_queue_ms=round(inference_queue_ms, 3),
                rule_evaluation=_rule_dicts(rule_evaluation),
                lineage={
                    "cache_key": session.key,
                    "provider": session.provider.name
                    if hasattr(session.provider, "name")
                    else request.provider,
                    "device": request.device,
                    "checksum": request.model_checksum,
                    **getattr(session.provider, "runtime_metadata", {}),
                    **task_runtime,
                },
                attempt_generation=request.attempt_generation,
                accepted=True,
            )


def _encode_frame(payload: bytes) -> bytes:
    return struct.pack(FRAME_HEADER, len(payload)) + payload


async def _read_exact_frame(reader: asyncio.StreamReader) -> bytes | None:
    header = await _read_exact(reader, 4)
    if header is None:
        return None
    (length,) = struct.unpack(FRAME_HEADER, header)
    if length < 0 or length > MAX_FRAME_BYTES:
        raise CrystalRuntimeError(IPCErrorCodes.INVALID_REQUEST, "Frame length is out of bounds.")
    return await _read_exact(reader, length)


async def _read_exact(reader: asyncio.StreamReader, n: int) -> bytes | None:
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        chunk = await reader.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


async def _write_response(writer: asyncio.StreamWriter, response: IPCInferenceResponse) -> None:
    payload = response.model_dump_json().encode("utf-8")
    writer.write(_encode_frame(payload))
    await writer.drain()


def _error_response(
    request_id: str,
    error_code: str,
    message: str,
    *,
    inspection_id: str = "",
    attempt_generation: int = 0,
    accepted: bool = False,
) -> IPCInferenceResponse:
    return IPCInferenceResponse(
        request_id=request_id,
        inspection_id=inspection_id,
        error_code=error_code,
        error_message=message,
        attempt_generation=attempt_generation,
        accepted=accepted,
    )


async def serve(
    *,
    socket_path: str = DEFAULT_SOCKET_PATH,
    cache_dir: str = DEFAULT_CACHE_DIR,
    max_sessions: int = DEFAULT_MAX_SESSIONS,
    max_memory_bytes: int = DEFAULT_MAX_MEMORY_BYTES,
    max_queue: int = DEFAULT_MAX_QUEUE,
    allowed_uid: int | None = None,
    log_level: str = "INFO",
    log_json: bool = True,
    runtime_config: RuntimeConfig | None = None,
) -> None:
    server = PersistentRuntimeServer(
        socket_path=socket_path,
        cache_dir=cache_dir,
        max_sessions=max_sessions,
        max_memory_bytes=max_memory_bytes,
        max_queue=max_queue,
        allowed_uid=allowed_uid,
        log_level=log_level,
        log_json=log_json,
        runtime_config=runtime_config,
    )
    await server.start()
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await server.stop()


__all__ = [
    "IPCInferenceRequest",
    "IPCInferenceResponse",
    "IPCErrorCodes",
    "PersistentRuntimeServer",
    "serve",
    "DEFAULT_SOCKET_PATH",
]
