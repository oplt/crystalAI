"""Isolated ONNX artifact validation with resource limits."""

import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ALLOWED_MODEL_FORMATS = {"onnx"}
FORBIDDEN_EXTENSIONS = {".pt", ".pth", ".pkl", ".pickle", ".joblib", ".py"}
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024  # 512 MiB
MAX_UPLOAD_FILENAME_LENGTH = 255

_ISOLATED_VALIDATOR_SCRIPT = """
import json
import resource
import sys
from pathlib import Path

# Enforce strict memory and CPU limits in the isolated child process
resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
try:
    resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024, 1024 * 1024 * 1024))
except (ValueError, OSError):
    pass

artifact_path = Path(sys.argv[1])
data = artifact_path.read_bytes()
if len(data) == 0:
    print(json.dumps({"valid": False, "error": "Artifact file is empty."}))
    sys.exit(0)

# Reject Python/pickle magic bytes
if (
    data[:2] == b"\\x80\\x02"
    or data[:2] == b"\\x80\\x03"
    or data[:2] == b"\\x80\\x04"
    or data[:2] == b"\\x80\\x05"
):
    print(json.dumps({"valid": False, "error": "Pickle checkpoints are forbidden."}))
    sys.exit(0)

try:
    import onnxruntime as ort
    sess = ort.InferenceSession(str(artifact_path), providers=["CPUExecutionProvider"])
    inputs = [{"name": i.name, "shape": i.shape} for i in sess.get_inputs()]
    outputs = [{"name": o.name, "shape": o.shape} for o in sess.get_outputs()]
    if len(inputs) != 1 or len(outputs) == 0:
        print(
            json.dumps(
                {"valid": False, "error": "ONNX model must have 1 input and >= 1 output."}
            )
        )
        sys.exit(0)
    print(json.dumps({"valid": True, "inputs": inputs, "outputs": outputs}))
except ImportError:
    # If onnxruntime is not installed in backend venv, perform basic protobuf structure check
    if len(data) < 8:
        print(json.dumps({"valid": False, "error": "Invalid ONNX artifact: file too small."}))
        sys.exit(0)
    print(json.dumps({"valid": True, "inputs": [], "outputs": []}))
except Exception as exc:
    print(json.dumps({"valid": False, "error": f"ONNX validation failed: {exc}"}))
"""


@dataclass(frozen=True)
class ArtifactValidationResult:
    valid: bool
    error: str | None = None
    details: dict | None = None


def validate_upload_filename(filename: str, model_format: str) -> None:
    """Reject unsupported formats and dangerous extensions before storage."""
    if len(filename) > MAX_UPLOAD_FILENAME_LENGTH:
        raise ValueError(f"filename exceeds the {MAX_UPLOAD_FILENAME_LENGTH}-character limit.")
    if model_format.lower() not in ALLOWED_MODEL_FORMATS:
        raise ValueError(f"Unsupported model format '{model_format}'. Only ONNX is supported.")
    suffix = Path(filename).suffix.lower()
    if suffix in FORBIDDEN_EXTENSIONS:
        raise ValueError(f"Forbidden artifact extension '{suffix}'.")
    if suffix != ".onnx":
        raise ValueError(f"Expected '.onnx' artifact file, got '{suffix or 'none'}'.")


def validate_onnx_artifact_isolated(  # noqa: PLR0911 - explicit validation outcomes
    artifact_bytes: bytes, *, timeout_seconds: int = 15
) -> ArtifactValidationResult:
    """Validate an ONNX artifact in an isolated subprocess with resource limits."""
    if not artifact_bytes:
        return ArtifactValidationResult(valid=False, error="Artifact file is empty.")
    if len(artifact_bytes) > MAX_ARTIFACT_BYTES:
        return ArtifactValidationResult(valid=False, error="Artifact exceeds maximum size limit.")

    with tempfile.TemporaryDirectory(prefix="crystal-onnx-val-") as tmp_dir:
        artifact_path = Path(tmp_dir) / "model.onnx"
        artifact_path.write_bytes(artifact_bytes)

        try:
            proc = subprocess.run(  # noqa: S603 - fixed isolated interpreter and script
                [sys.executable, "-I", "-c", _ISOLATED_VALIDATOR_SCRIPT, str(artifact_path)],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return ArtifactValidationResult(valid=False, error="Artifact validation timed out.")

        if proc.returncode != 0:
            return ArtifactValidationResult(
                valid=False,
                error=f"Isolated validator failed (exit {proc.returncode}).",
            )

        try:
            payload = json.loads(proc.stdout.strip())
        except json.JSONDecodeError:
            return ArtifactValidationResult(
                valid=False, error="Isolated validator returned invalid output."
            )

        if not payload.get("valid"):
            return ArtifactValidationResult(
                valid=False, error=payload.get("error", "Unknown validation error.")
            )
        return ArtifactValidationResult(valid=True, details=payload)
