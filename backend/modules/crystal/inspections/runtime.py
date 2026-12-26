"""Versioned backend-to-runtime inference contract and subprocess adapter.

The backend never imports the runtime package. The standalone CLI is invoked as
a separate process with bounded timeouts and JSON-only stdout.
"""

from __future__ import annotations

import asyncio
import json
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Protocol

from backend.core.config import settings
from backend.modules.crystal.inspections.schemas import (
    RuleEvaluationContract,
    RuntimeDetection,
    RuntimeInferenceRequest,
    RuntimeInferenceResponse,
)

RUNTIME_CONTRACT_VERSION = "1.0"
MAX_STAGE_ARTIFACT_BYTES = 100 * 1024 * 1024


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
    ) -> RuntimeInferenceResponse:
        """Execute one versioned inference request."""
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
    def _option(args: list[str], name: str, value: Any) -> None:
        if value is not None:
            args.extend([name, str(value)])

    @staticmethod
    def _provider_for_request(
        request: RuntimeInferenceRequest, runtime: dict[str, Any], model_path: Path | None
    ) -> str:
        if request.stage_manifest is not None:
            return "mock"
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
        provider = self._provider_for_request(request, runtime, model_path)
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
        ]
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
                timeout=self.timeout_seconds,
                check=False,
            )

    async def infer(  # noqa: C901 - bounded subprocess response validation
        self,
        request: RuntimeInferenceRequest,
        *,
        image_bytes: bytes,
        model_bytes: bytes | None,
        stage_artifacts: dict[str, bytes] | None = None,
    ) -> RuntimeInferenceResponse:
        try:
            completed = await asyncio.to_thread(
                self._run_subprocess, request, image_bytes, model_bytes, stage_artifacts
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

        if completed.returncode != 0:
            # CLI exit 1 denotes invalid input/model/output; repeating it cannot
            # repair the artifact. Infrastructure signals remain retryable.
            retryable = completed.returncode not in {1, 2}
            raise RuntimeContractError(
                "RUNTIME_FAILED",
                f"Runtime inference failed with exit code {completed.returncode}.",
                retryable=retryable,
            )
        try:
            payload = json.loads(completed.stdout)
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
            if payload["contract_version"] != request.contract_version:
                raise ValueError("Runtime contract version mismatch")
            if payload["inspection_id"] != request.inspection_id:
                raise ValueError("Runtime inspection identity mismatch")
            if payload["model_id"] != expected_model_id:
                raise ValueError("Runtime model identity mismatch")
            if (
                payload["model_version"] != request.model_version
                or payload.get("model_version_id", request.model_version_id)
                != request.model_version_id
            ):
                raise ValueError("Runtime model version mismatch")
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
                lineage=payload.get("lineage", {}),
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeContractError(
                "RUNTIME_CONTRACT_INVALID", "Runtime returned an invalid response contract."
            ) from exc


__all__ = [
    "RUNTIME_CONTRACT_VERSION",
    "RuleEvaluationContract",
    "RuntimeClient",
    "RuntimeContractError",
    "RuntimeDetection",
    "RuntimeInferenceRequest",
    "RuntimeInferenceResponse",
    "SubprocessRuntimeClient",
]
