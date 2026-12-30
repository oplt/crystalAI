"""Versioned backend-to-runtime inference contract and subprocess adapter.

The backend never imports the runtime package. The standalone CLI is invoked as
a separate process with bounded timeouts and JSON-only stdout.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shlex
import socket
import stat
import struct
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from backend.core.config import settings
from backend.modules.crystal.inspections.schemas import (
    RuleEvaluationContract,
    RuntimeDetection,
    RuntimeInferenceRequest,
    RuntimeInferenceResponse,
)

RUNTIME_CONTRACT_VERSION = "1.0"
MAX_STAGE_ARTIFACT_BYTES = 100 * 1024 * 1024

# Persistent local IPC wire contract (length-delimited JSON over a Unix-domain
# socket). The backend and the persistent runtime share this schema; the
# backend never imports the runtime package.
IPC_CONTRACT_VERSION = "1.0"
IPC_MAX_FRAME_BYTES = 64 * 1024 * 1024
IPC_FRAME_HEADER = "!I"
DEFAULT_PERSISTENT_SOCKET = str(
    Path(tempfile.gettempdir()) / f"crystal-runtime-{os.getuid()}" / "runtime.sock"
)


class IPCInferenceRequest(BaseModel):
    """Versioned inference request carried over the local IPC channel."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    inspection_id: str = Field(min_length=1)
    contract_version: str = Field(default=IPC_CONTRACT_VERSION)
    model_version_id: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    model_id: str | None = None
    model_checksum: str = Field(min_length=1)
    image_checksum: str = Field(min_length=1)
    image_bytes: str
    model_bytes: str | None = None
    provider: str = "mock"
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
    rule_evaluation: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    error_code: str | None = None
    stage_results: list[dict[str, Any]] = Field(default_factory=list)
    lineage: dict[str, Any] = Field(default_factory=dict)
    attempt_generation: int = Field(ge=0, default=0)
    accepted: bool = True


class IPCErrorCodes:
    OVERLOAD = "OVERLOAD"
    UNAUTHORIZED = "UNAUTHORIZED"
    INVALID_REQUEST = "INVALID_REQUEST"
    STALE_ATTEMPT = "STALE_ATTEMPT"
    ATTEMPT_FENCED = "ATTEMPT_FENCED"
    ARTIFACT_INVALID = "ARTIFACT_INVALID"
    SESSION_LOAD_FAILED = "SESSION_LOAD_FAILED"
    PROVIDER_DEVICE_UNSUPPORTED = "PROVIDER_DEVICE_UNSUPPORTED"
    RUNTIME_TIMEOUT = "RUNTIME_TIMEOUT"
    RUNTIME_UNAVAILABLE = "RUNTIME_UNAVAILABLE"
    INFERENCE_FAILED = "INFERENCE_FAILED"
    CONTRACT_INVALID = "CONTRACT_INVALID"


class RuntimeContractError(RuntimeError):
    """A safe, classified runtime transport or contract failure."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class RuntimeClient(Protocol):
    async def infer(
        self,
        request: RuntimeInferenceRequest,
        *,
        image_bytes: bytes,
        model_bytes: bytes | None,
        stage_artifacts: dict[str, bytes] | None = None,
        attempt_generation: int = 0,
        deadline_seconds: float | None = None,
    ) -> RuntimeInferenceResponse:
        """Execute one versioned inference request.

        ``attempt_generation`` and ``deadline_seconds`` are carried for
        attempt fencing against the persistent runtime; the subprocess adapter
        accepts them for signature compatibility and uses the deadline to bound
        its own subprocess timeout.
        """
        ...


class SubprocessRuntimeClient:
    """Invoke the standalone runtime CLI without importing its dependencies."""

    def __init__(
        self, command: str | list[str] | None = None, timeout_seconds: float | None = None
    ) -> None:
        configured = command or getattr(settings, "CRYSTAL_RUNTIME_COMMAND", "crystal-runtime")
        self.command = shlex.split(configured) if isinstance(configured, str) else list(configured)
        if not self.command:
            raise ValueError("CRYSTAL_RUNTIME_COMMAND must not be empty")
        self.timeout_seconds = timeout_seconds or getattr(
            settings, "CRYSTAL_RUNTIME_TIMEOUT_SECONDS", 30.0
        )

    @staticmethod
    def _runtime_error_detail(stderr: str | None) -> str:
        """Return only the bounded CLI error line, never raw stderr secrets."""
        for line in reversed((stderr or "").splitlines()):
            value = line.strip()
            if not value.startswith("Error:"):
                continue
            detail = value.removeprefix("Error:").strip()
            detail = re.sub(r"(?<=://)[^/\s@]+@", "***@", detail)
            return detail[:300]
        return ""

    @staticmethod
    def _option(args: list[str], name: str, value: Any) -> None:
        if value is not None:
            args.extend([name, str(value)])

    @staticmethod
    def _provider_for_request(runtime: dict[str, Any], model_path: Path | None) -> str:
        provider = str(runtime.get("provider", "onnx"))
        if provider == "onnx" and model_path is None:
            raise RuntimeContractError(
                "MODEL_ARTIFACT_MISSING", "An ONNX model artifact is required."
            )
        return provider

    @staticmethod
    def _stage_command_options(
        request: RuntimeInferenceRequest,
        runtime: dict[str, Any],
        artifact_dir: Path | None,
    ) -> list[str]:
        manifest = request.stage_manifest
        if manifest is None:
            return []
        if (
            manifest.get("model_version_id") != request.model_version_id
            or manifest.get("model_version") != request.model_version
        ):
            raise RuntimeContractError(
                "STAGE_IDENTITY_MISMATCH",
                "Stage manifest model lineage does not match the request.",
            )
        options = [
            "--stage-manifest",
            json.dumps(manifest, separators=(",", ":")),
            "--artifact-dir",
            str(artifact_dir or Path("artifacts")),
        ]
        if runtime.get("allow_test_artifacts"):
            options.append("--allow-test-artifacts")
        return options

    def _command_for(
        self,
        request: RuntimeInferenceRequest,
        image_path: Path,
        model_path: Path | None,
        artifact_dir: Path | None = None,
    ) -> list[str]:
        runtime = request.runtime
        provider = self._provider_for_request(runtime, model_path)
        args = [
            *self.command,
            "--image",
            str(image_path),
            "--provider",
            provider,
            "--rules",
            json.dumps(request.rules, separators=(",", ":")),
            "--model-version",
            request.model_version,
            "--model-version-id",
            request.model_version_id,
            "--contract-version",
            request.contract_version,
            "--inspection-id",
            request.inspection_id,
            "--model-id",
            str(runtime.get("model_id", request.model_version_id)),
            "--task",
            str(runtime.get("task", "object_detection")),
            "--model-checksum",
            request.model_checksum,
        ]
        signature = runtime.get("signature")
        if signature is not None:
            args.extend(["--signature", json.dumps(signature, separators=(",", ":"))])
        args.extend(self._stage_command_options(request, runtime, artifact_dir))
        if model_path is not None:
            args.extend(["--model", str(model_path)])
        option_map = {
            "output_format": "--output-format",
            "output_layout": "--output-layout",
            "input_width": "--input-width",
            "input_height": "--input-height",
            "input_name": "--input-name",
            "output_name": "--output-name",
            "resize_strategy": "--resize-strategy",
            "confidence_threshold": "--confidence",
            "iou_threshold": "--iou",
            "max_detections": "--max-detections",
        }
        for key, option in option_map.items():
            self._option(args, option, runtime.get(key))
        for key, option in (("mean", "--mean"), ("std", "--std")):
            values = runtime.get(key)
            if values is not None:
                args.append(option)
                args.extend(str(value) for value in values)
        class_names = runtime.get("class_names")
        if class_names:
            args.extend(["--class-names", ",".join(str(name) for name in class_names)])
        if runtime.get("normalized_boxes"):
            args.append("--normalized-boxes")
        return args

    def _run_subprocess(
        self,
        request: RuntimeInferenceRequest,
        image_bytes: bytes,
        model_bytes: bytes | None,
        stage_artifacts: dict[str, bytes] | None = None,
        timeout_seconds: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        # Keep temporary files alive until the subprocess finishes even if the
        # awaiting task is cancelled while this thread is still running.
        with tempfile.TemporaryDirectory(prefix="crystal-inspection-") as directory:
            root = Path(directory)
            image_path = root / "evidence.img"
            image_path.write_bytes(image_bytes)
            model_path = None
            if model_bytes is not None:
                model_path = root / "model.onnx"
                model_path.write_bytes(model_bytes)
            artifact_dir = root / "artifacts"
            if request.stage_manifest is not None:
                artifact_dir.mkdir()
                for local_name, content in (stage_artifacts or {}).items():
                    if (
                        not local_name
                        or local_name in {".", ".."}
                        or Path(local_name).name != local_name
                        or not content
                        or len(content) > MAX_STAGE_ARTIFACT_BYTES
                    ):
                        raise RuntimeContractError(
                            "STAGE_ARTIFACT_INVALID", "Invalid stage artifact filename or size."
                        )
                    (artifact_dir / local_name).write_bytes(content)
            command = self._command_for(request, image_path, model_path, artifact_dir)
            return subprocess.run(  # noqa: S603 - configured executable, no shell
                command,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds if timeout_seconds is None else timeout_seconds,
                check=False,
            )

    async def infer(
        self,
        request: RuntimeInferenceRequest,
        *,
        image_bytes: bytes,
        model_bytes: bytes | None,
        stage_artifacts: dict[str, bytes] | None = None,
        attempt_generation: int = 0,
        deadline_seconds: float | None = None,
    ) -> RuntimeInferenceResponse:
        if attempt_generation < 0:
            raise RuntimeContractError(IPCErrorCodes.INVALID_REQUEST, "Invalid attempt generation.")
        timeout = self.timeout_seconds
        if deadline_seconds is not None:
            timeout = min(timeout, max(0.0, deadline_seconds))
        try:
            completed = await asyncio.to_thread(
                self._run_subprocess, request, image_bytes, model_bytes, stage_artifacts, timeout
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeContractError(
                "RUNTIME_TIMEOUT", "Runtime inference timed out.", retryable=True
            ) from exc
        except OSError as exc:
            raise RuntimeContractError(
                "RUNTIME_UNAVAILABLE",
                "Runtime executable or temporary files unavailable.",
                retryable=True,
            ) from exc

        return _subprocess_response_to_contract(completed, request)


def _validated_subprocess_payload(stdout: str, request: RuntimeInferenceRequest) -> dict:
    payload = json.loads(stdout)
    if not isinstance(payload, dict):
        raise ValueError("Runtime response must be a JSON object")
    required = {
        "contract_version",
        "inspection_id",
        "model_id",
        "model_version",
        "detections",
        "inference_time_ms",
        "latency",
        "rule_evaluation",
    }
    if not required.issubset(payload):
        raise ValueError("Runtime response is missing contract fields")
    if not isinstance(payload["latency"], dict) or "total_ms" not in payload["latency"]:
        raise ValueError("Runtime response is missing total latency")
    expected_model_id = str(
        request.runtime.get(
            "model_id",
            request.stage_manifest.get("model_id", request.model_version_id)
            if request.stage_manifest is not None
            else request.model_version_id,
        )
    )
    if (
        payload["contract_version"] != request.contract_version
        or payload["inspection_id"] != request.inspection_id
        or payload["model_id"] != expected_model_id
        or payload["model_version"] != request.model_version
        or payload.get("model_version_id", request.model_version_id) != request.model_version_id
    ):
        raise ValueError("Runtime response identity mismatch")
    if not isinstance(payload.get("lineage", {}), dict):
        raise ValueError("Runtime lineage must be an object")
    return payload


def _subprocess_response_to_contract(
    completed: subprocess.CompletedProcess[str], request: RuntimeInferenceRequest
) -> RuntimeInferenceResponse:
    if completed.returncode != 0:
        # CLI exit 1 denotes invalid input/model/output; infrastructure errors
        # may be retried under the worker's fenced attempt policy.
        detail = SubprocessRuntimeClient._runtime_error_detail(completed.stderr)
        message = f"Runtime inference failed with exit code {completed.returncode}."
        if detail:
            message = f"{message} {detail}"
        raise RuntimeContractError(
            "RUNTIME_FAILED", message, retryable=completed.returncode not in {1, 2}
        )
    try:
        payload = _validated_subprocess_payload(completed.stdout, request)
        lineage = dict(payload.get("lineage", {}))
        if "provider" not in lineage and isinstance(payload.get("provider"), str):
            lineage["provider"] = payload["provider"]
        return RuntimeInferenceResponse(
            contract_version=payload["contract_version"],
            inspection_id=payload["inspection_id"],
            model_id=payload["model_id"],
            model_version_id=payload.get("model_version_id", request.model_version_id),
            model_version=payload["model_version"],
            detections=payload["detections"],
            inference_latency_ms=payload["inference_time_ms"],
            runtime_latency_ms=payload["latency"]["total_ms"],
            rule_evaluation=payload["rule_evaluation"],
            error_message=payload.get("error_message"),
            stage_results=payload.get("stage_results", []),
            lineage=lineage,
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeContractError(
            "RUNTIME_CONTRACT_INVALID", "Runtime returned an invalid response contract."
        ) from exc


def _encode_frame(payload: bytes) -> bytes:
    if len(payload) > IPC_MAX_FRAME_BYTES:
        raise RuntimeContractError(
            IPCErrorCodes.INVALID_REQUEST, "Persistent runtime request exceeds the IPC limit."
        )
    return struct.pack(IPC_FRAME_HEADER, len(payload)) + payload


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


async def _read_exact_frame(reader: asyncio.StreamReader) -> bytes | None:
    header = await _read_exact(reader, 4)
    if header is None:
        return None
    (length,) = struct.unpack(IPC_FRAME_HEADER, header)
    if length < 0 or length > IPC_MAX_FRAME_BYTES:
        raise RuntimeContractError(
            IPCErrorCodes.INVALID_REQUEST, "IPC frame length is out of bounds."
        )
    return await _read_exact(reader, length)


def _ipc_error_retryable(error_code: str) -> bool:
    non_retryable = {
        IPCErrorCodes.INVALID_REQUEST,
        IPCErrorCodes.STALE_ATTEMPT,
        IPCErrorCodes.ATTEMPT_FENCED,
        IPCErrorCodes.ARTIFACT_INVALID,
        IPCErrorCodes.PROVIDER_DEVICE_UNSUPPORTED,
        IPCErrorCodes.CONTRACT_INVALID,
        IPCErrorCodes.UNAUTHORIZED,
    }
    return error_code not in non_retryable


def _validated_ipc_response(
    frame: bytes,
    ipc_request: IPCInferenceRequest,
    request: RuntimeInferenceRequest,
) -> RuntimeInferenceResponse:
    try:
        response = IPCInferenceResponse.model_validate_json(frame)
    except Exception as exc:
        raise RuntimeContractError(
            IPCErrorCodes.CONTRACT_INVALID,
            f"Persistent runtime returned an invalid response: {exc}.",
        ) from exc
    if (
        response.request_id != ipc_request.request_id
        or response.inspection_id != request.inspection_id
        or response.contract_version != IPC_CONTRACT_VERSION
        or response.attempt_generation != ipc_request.attempt_generation
    ):
        raise RuntimeContractError(
            IPCErrorCodes.ATTEMPT_FENCED,
            "Persistent runtime response identity does not match the request.",
        )
    if response.error_code:
        if response.error_code not in {
            value for name, value in vars(IPCErrorCodes).items() if name.isupper()
        }:
            raise RuntimeContractError(
                IPCErrorCodes.CONTRACT_INVALID, "Persistent runtime returned an unknown error code."
            )
        raise RuntimeContractError(
            response.error_code,
            response.error_message or "Persistent runtime returned an error.",
            retryable=_ipc_error_retryable(response.error_code),
        )
    required_fields = {
        "model_id",
        "model_version_id",
        "model_version",
        "detections",
        "inference_time_ms",
        "runtime_latency_ms",
        "rule_evaluation",
        "lineage",
    }
    if (
        not response.accepted
        or not required_fields.issubset(response.model_fields_set)
        or not {"decision", "results"}.issubset(response.rule_evaluation)
        or response.lineage.get("checksum") != request.model_checksum
        or response.model_id != str(request.runtime.get("model_id", request.model_version_id))
        or response.model_version_id != request.model_version_id
        or response.model_version != request.model_version
    ):
        raise RuntimeContractError(
            IPCErrorCodes.CONTRACT_INVALID,
            "Persistent runtime response is missing verified result fields.",
        )
    return _ipc_response_to_contract(response)


class PersistentRuntimeClient:
    """Client for the persistent local IPC runtime server.

    Sends length-delimited JSON requests over a restricted Unix-domain socket
    and carries attempt generation plus deadline for attempt fencing. It never
    auto-retries an ambiguous timed-out request; a timeout surfaces as a
    retryable ``RUNTIME_TIMEOUT`` and the caller controls any retry with a new
    generation. When the server is unavailable it raises ``RUNTIME_UNAVAILABLE``
    so the one-shot CLI rollback path can take over.
    """

    def __init__(
        self,
        socket_path: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self.socket_path = socket_path or getattr(
            settings, "CRYSTAL_PERSISTENT_RUNTIME_SOCKET", DEFAULT_PERSISTENT_SOCKET
        )
        self.timeout_seconds = timeout_seconds or getattr(
            settings, "CRYSTAL_RUNTIME_TIMEOUT_SECONDS", 30.0
        )

    def _verify_socket_path(self) -> None:
        path = Path(self.socket_path)
        try:
            parent = path.parent.lstat()
            endpoint = path.lstat()
        except FileNotFoundError:
            return  # The connection attempt reports RUNTIME_UNAVAILABLE.
        if (
            parent.st_uid != os.getuid()
            or not stat.S_ISDIR(parent.st_mode)
            or stat.S_IMODE(parent.st_mode) & 0o077
            or endpoint.st_uid != os.getuid()
            or not stat.S_ISSOCK(endpoint.st_mode)
        ):
            raise RuntimeContractError(
                IPCErrorCodes.UNAUTHORIZED, "Persistent runtime socket is not private and owned."
            )

    def _remaining_timeout(self, deadline_ms: float | None) -> float:
        if deadline_ms is None:
            return self.timeout_seconds
        remaining = (deadline_ms - time.time() * 1000.0) / 1000.0
        if remaining <= 0:
            raise RuntimeContractError(
                IPCErrorCodes.RUNTIME_TIMEOUT, "Request deadline expired.", retryable=True
            )
        return min(self.timeout_seconds, remaining)

    @staticmethod
    def _verify_peer(writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("socket")
        if peer is None or not hasattr(socket, "SO_PEERCRED"):
            raise RuntimeContractError(
                IPCErrorCodes.UNAUTHORIZED, "Cannot verify persistent runtime peer."
            )
        credentials = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, peer_uid, _gid = struct.unpack("3i", credentials)
        if peer_uid != os.getuid():
            raise RuntimeContractError(
                IPCErrorCodes.UNAUTHORIZED, "Persistent runtime peer UID does not match."
            )

    async def infer(
        self,
        request: RuntimeInferenceRequest,
        *,
        image_bytes: bytes,
        model_bytes: bytes | None,
        stage_artifacts: dict[str, bytes] | None = None,
        attempt_generation: int = 0,
        deadline_seconds: float | None = None,
    ) -> RuntimeInferenceResponse:
        deadline_ms = None
        if deadline_seconds is not None:
            deadline_ms = (time.time() + deadline_seconds) * 1000.0
        elif self.timeout_seconds is not None:
            deadline_ms = (time.time() + self.timeout_seconds) * 1000.0

        runtime = request.runtime
        ipc_request = IPCInferenceRequest(
            request_id=str(uuid.uuid4()),
            inspection_id=request.inspection_id,
            model_version_id=request.model_version_id,
            model_version=request.model_version,
            model_id=str(runtime.get("model_id", request.model_version_id)),
            model_checksum=request.model_checksum,
            image_checksum=request.image_checksum,
            image_bytes=base64.b64encode(image_bytes).decode("ascii"),
            model_bytes=(
                base64.b64encode(model_bytes).decode("ascii") if model_bytes is not None else None
            ),
            provider=str(runtime.get("provider", "mock")),
            device=settings.CRYSTAL_PERSISTENT_RUNTIME_DEVICE,
            options=dict(runtime),
            rules=list(request.rules),
            stage_manifest=request.stage_manifest,
            stage_artifacts=(
                {
                    name: base64.b64encode(content).decode("ascii")
                    for name, content in (stage_artifacts or {}).items()
                }
                if stage_artifacts
                else None
            ),
            attempt_generation=int(attempt_generation),
            deadline_ms=deadline_ms,
        )

        reader: asyncio.StreamReader | None = None
        writer: asyncio.StreamWriter | None = None
        try:
            self._verify_socket_path()
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(self.socket_path),
                timeout=self._remaining_timeout(deadline_ms),
            )
            self._verify_peer(writer)
            payload = ipc_request.model_dump_json().encode("utf-8")
            writer.write(_encode_frame(payload))
            await asyncio.wait_for(writer.drain(), timeout=self._remaining_timeout(deadline_ms))
            frame = await asyncio.wait_for(
                _read_exact_frame(reader), timeout=self._remaining_timeout(deadline_ms)
            )
            if frame is None:
                raise RuntimeContractError(
                    IPCErrorCodes.RUNTIME_UNAVAILABLE,
                    "Persistent runtime closed the connection without a response.",
                    retryable=True,
                )
            return _validated_ipc_response(frame, ipc_request, request)
        except TimeoutError as exc:
            raise RuntimeContractError(
                IPCErrorCodes.RUNTIME_TIMEOUT,
                "Persistent runtime inference timed out.",
                retryable=True,
            ) from exc
        except OSError as exc:
            raise RuntimeContractError(
                IPCErrorCodes.RUNTIME_UNAVAILABLE,
                "Persistent runtime is unavailable; use the one-shot CLI rollback.",
                retryable=True,
            ) from exc
        finally:
            if writer is not None:
                try:
                    writer.close()
                    await writer.wait_closed()
                except (ConnectionResetError, OSError):
                    pass


def _ipc_response_to_contract(response: IPCInferenceResponse) -> RuntimeInferenceResponse:
    detections = [
        RuntimeDetection(
            class_id=int(item.get("class_id", 0)),
            class_name=str(item.get("class_name", "")),
            label=item.get("label"),
            confidence=float(item.get("confidence", 0.0)),
            bbox=list(item.get("bbox", [0.0, 0.0, 0.0, 0.0])),
            mask=item.get("mask"),
            anomaly_score=item.get("anomaly_score"),
            heatmap=item.get("heatmap"),
            area_px=item.get("area_px"),
            measurements=item.get("measurements", {}) or {},
            text=item.get("text"),
            text_confidence=item.get("text_confidence"),
        )
        for item in response.detections
    ]
    rule_evaluation = RuleEvaluationContract.model_validate(
        {
            "decision": (response.rule_evaluation or {}).get("decision", "PASS"),
            "results": (response.rule_evaluation or {}).get("results", []),
        }
    )
    return RuntimeInferenceResponse(
        contract_version=response.contract_version,
        inspection_id=response.inspection_id,
        model_id=response.model_id or "",
        model_version_id=response.model_version_id,
        model_version=response.model_version,
        detections=detections,
        inference_latency_ms=response.inference_time_ms,
        runtime_latency_ms=response.runtime_latency_ms,
        rule_evaluation=rule_evaluation,
        error_message=response.error_message,
        stage_results=response.stage_results,
        lineage=response.lineage,
    )


__all__ = [
    "IPC_CONTRACT_VERSION",
    "RUNTIME_CONTRACT_VERSION",
    "IPCErrorCodes",
    "IPCInferenceRequest",
    "IPCInferenceResponse",
    "PersistentRuntimeClient",
    "RuleEvaluationContract",
    "RuntimeClient",
    "RuntimeContractError",
    "RuntimeDetection",
    "RuntimeInferenceRequest",
    "RuntimeInferenceResponse",
    "SubprocessRuntimeClient",
]
