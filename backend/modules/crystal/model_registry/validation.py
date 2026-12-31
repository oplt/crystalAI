"""ONNX validation in a separate process with enforced resource limits.

This does not provide filesystem, network or syscall sandboxing.
"""

import json
import logging
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

ALLOWED_MODEL_FORMATS = {"onnx", "pt"}
FORBIDDEN_EXTENSIONS = {".pth", ".pkl", ".pickle", ".joblib", ".py"}
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024  # 512 MiB
MAX_UPLOAD_FILENAME_LENGTH = 255

_VALIDATOR_SCRIPT = Path(__file__).with_name("artifact_validator.py")


@dataclass(frozen=True)
class ArtifactValidationResult:
    valid: bool
    error: str | None = None
    details: dict | None = None


def validate_upload_filename(filename: str, model_format: str) -> None:
    """Reject unsupported formats and dangerous extensions before storage."""
    if len(filename) > MAX_UPLOAD_FILENAME_LENGTH:
        raise ValueError(f"filename exceeds the {MAX_UPLOAD_FILENAME_LENGTH}-character limit.")
    normalized_format = model_format.lower()
    if normalized_format not in ALLOWED_MODEL_FORMATS:
        raise ValueError(f"Unsupported model format '{model_format}'. Use ONNX or a YOLO .pt file.")
    suffix = Path(filename).suffix.lower()
    if suffix in FORBIDDEN_EXTENSIONS:
        raise ValueError(f"Forbidden artifact extension '{suffix}'.")
    expected_suffix = f".{normalized_format}"
    if suffix != expected_suffix:
        raise ValueError(f"Expected '{expected_suffix}' artifact file, got '{suffix or 'none'}'.")


def validate_onnx_artifact_isolated(  # noqa: PLR0911 - explicit validation outcomes
    artifact_bytes: bytes,
    *,
    timeout_seconds: float = 15,
    metadata: dict | None = None,
    infer_signature: bool = False,
) -> ArtifactValidationResult:
    """Validate an ONNX artifact in an isolated subprocess with resource limits."""
    if not artifact_bytes:
        return ArtifactValidationResult(valid=False, error="Artifact file is empty.")
    if len(artifact_bytes) > MAX_ARTIFACT_BYTES:
        return ArtifactValidationResult(valid=False, error="Artifact exceeds maximum size limit.")

    with tempfile.TemporaryDirectory(prefix="crystal-onnx-val-") as tmp_dir:
        artifact_path = Path(tmp_dir) / "model.onnx"
        artifact_path.write_bytes(artifact_bytes)

        # File-backed capture is bounded by the child's RLIMIT_FSIZE, unlike PIPE capture.
        with (
            (Path(tmp_dir) / "stdout").open("w+") as stdout,
            (Path(tmp_dir) / "stderr").open("w+") as stderr,
        ):
            try:
                proc = subprocess.run(  # noqa: S603 - fixed interpreter and validator
                    [
                        sys.executable,
                        "-I",
                        str(_VALIDATOR_SCRIPT),
                        str(artifact_path),
                        json.dumps(metadata or {}),
                        *(["--infer-signature"] if infer_signature else []),
                    ],
                    stdout=stdout,
                    stderr=stderr,
                    cwd=tmp_dir,
                    env={
                        "PATH": "/usr/bin:/bin",
                        "OMP_NUM_THREADS": "1",
                        "OPENBLAS_NUM_THREADS": "1",
                    },
                    timeout=timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return ArtifactValidationResult(valid=False, error="Artifact validation timed out.")
            if proc.returncode != 0:
                stderr.seek(0)
                logger.error(
                    "Resource-limited validator exited with code %d; stderr tail:\n%s",
                    proc.returncode,
                    stderr.read()[-4000:],
                    extra={"event": "model_validator_subprocess_failed"},
                )
                return ArtifactValidationResult(
                    valid=False, error="Resource-limited validator failed."
                )
            stdout.seek(0)
            try:
                payload = json.loads(stdout.read())
                if not isinstance(payload, dict) or not isinstance(payload.get("valid"), bool):
                    raise ValueError("Invalid validation response")
            except (ValueError, UnicodeError):
                return ArtifactValidationResult(
                    valid=False, error="Validator returned invalid output."
                )

        if not payload.get("valid"):
            return ArtifactValidationResult(
                valid=False, error=payload.get("error", "Unknown validation error.")
            )
        return ArtifactValidationResult(valid=True, details=payload)
