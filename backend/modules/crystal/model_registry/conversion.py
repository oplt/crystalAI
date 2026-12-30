"""Resource-bounded conversion of uploaded Ultralytics checkpoints."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
from pathlib import Path

from backend.core.config import settings
from backend.modules.crystal.model_registry.validation import MAX_ARTIFACT_BYTES

CONVERSION_TIMEOUT_SECONDS = 300
_CONVERTER_SCRIPT = Path(__file__).with_name("convert_yolo_checkpoint.py")
_YOLO_TASKS = {
    "object_detection": "detect",
    "classification": "classify",
}


def convert_yolo_checkpoint(checkpoint: bytes, *, task_type: str) -> bytes:
    task = _YOLO_TASKS.get(task_type)
    if task is None:
        raise ValueError(f"YOLO checkpoint conversion does not support task '{task_type}'.")
    if not checkpoint or len(checkpoint) > MAX_ARTIFACT_BYTES:
        raise ValueError("YOLO checkpoint is empty or exceeds the maximum artifact size.")

    python = (settings.CRYSTAL_TRAINING_PYTHON or "").strip()
    if not python or not Path(python).is_file() or not os.access(python, os.X_OK):
        raise RuntimeError("The isolated YOLO conversion environment is unavailable.")

    with tempfile.TemporaryDirectory(prefix="crystal-yolo-conversion-") as temporary_dir:
        root = Path(temporary_dir)
        checkpoint_path = root / "checkpoint.pt"
        output_path = root / "model.onnx"
        checkpoint_path.write_bytes(checkpoint)
        config_dir = root / "ultralytics"
        config_dir.mkdir()
        environment = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": temporary_dir,
            "XDG_CACHE_HOME": temporary_dir,
            "ULTRALYTICS_CONFIG_DIR": str(config_dir),
            "PYTHONUNBUFFERED": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "TORCH_NUM_THREADS": "1",
            "YOLO_OFFLINE": "true",
            "ULTRALYTICS_OFFLINE": "true",
            "ULTRALYTICS_AUTOUPDATE": "false",
            "CRYSTAL_CONVERSION_MAX_BYTES": str(MAX_ARTIFACT_BYTES),
            "CRYSTAL_CONVERSION_CPU_SECONDS": str(CONVERSION_TIMEOUT_SECONDS),
        }
        with tempfile.TemporaryFile() as stderr:
            try:
                process = subprocess.Popen(  # noqa: S603 - configured interpreter, fixed converter script
                    [
                        python,
                        "-I",
                        str(_CONVERTER_SCRIPT),
                        str(checkpoint_path),
                        str(output_path),
                        task,
                    ],
                    cwd=temporary_dir,
                    env=environment,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr,
                    start_new_session=True,
                )
            except OSError as exc:
                raise RuntimeError("Could not start the isolated YOLO converter.") from exc
            try:
                return_code = process.wait(timeout=CONVERSION_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired as exc:
                _stop_process_group(process)
                raise RuntimeError("YOLO checkpoint conversion timed out.") from exc
        if return_code != 0 or not output_path.is_file():
            raise RuntimeError(
                "Could not convert this file as a supported Ultralytics YOLO checkpoint."
            )
        if output_path.stat().st_size <= 0 or output_path.stat().st_size > MAX_ARTIFACT_BYTES:
            raise RuntimeError("Converted ONNX artifact is empty or exceeds the maximum size.")
        return output_path.read_bytes()


def _stop_process_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=2)
    except ProcessLookupError:
        return
