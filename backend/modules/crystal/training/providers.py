from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Protocol

import yaml

from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.datasets.models import CrystalDatasetVersion
from backend.modules.crystal.training.anomaly_package import training_source_dir
from backend.modules.crystal.training.checkpoint_io import (
    sandbox_command,
    source_bytes,
    source_checkpoint,
)
from backend.modules.crystal.training.schemas import (
    ANOMALY_BASE_MODELS,
    APPROVED_BASE_MODELS,
    SUPERVISED_BASE_MODELS,
    ValidatedTrainingConfig,
)

logger = logging.getLogger(__name__)

_POLL_INTERVAL_SECONDS = 0.25
_MAX_RESULT_BYTES = 64 * 1024
_LOG_READ_CHUNK_BYTES = 8192
_MAX_LOG_LINES = 100

_CONCURRENCY_LOCK = threading.Lock()
_ACTIVE_SLOTS: dict[str, int] = {"cpu": 0, "gpu": 0}


@dataclass(frozen=True)
class TrainingProviderResult:
    metrics: dict
    logs: list[str]
    portable_export: dict
    export_checksum: str | None = None
    export_storage_key: str | None = None


class TrainingProvider(Protocol):
    name: str
    execute: Any


class _BoundedLogCapture:
    """Continuously drain a subprocess pipe into a bounded byte buffer."""

    def __init__(self, stream: IO[bytes] | None, *, max_bytes: int) -> None:
        self._stream = stream
        self._max_bytes = max(1, int(max_bytes))
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self.total_bytes = 0
        self.truncated = False
        self._thread: threading.Thread | None = None
        if stream is not None:
            self._thread = threading.Thread(target=self._drain, daemon=True)
            self._thread.start()

    def _drain(self) -> None:
        stream = self._stream
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(_LOG_READ_CHUNK_BYTES)
                if not chunk:
                    break
                with self._lock:
                    self.total_bytes += len(chunk)
                    if len(chunk) >= self._max_bytes:
                        self._buffer = bytearray(chunk[-self._max_bytes :])
                        self.truncated = True
                    else:
                        overflow = len(self._buffer) + len(chunk) - self._max_bytes
                        if overflow > 0:
                            del self._buffer[:overflow]
                            self.truncated = True
                        self._buffer.extend(chunk)
        except Exception:
            # Pipe closed or errored during teardown; draining stops cleanly.
            return
        finally:
            with suppress(OSError):
                stream.close()

    def join(self, timeout: float = 5.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def text(self) -> str:
        with self._lock:
            return self._buffer.decode("utf-8", errors="replace")


@contextmanager
def _acquire_device_slot(
    device: str,
    *,
    max_cpu_concurrency: int,
    max_gpu_concurrency: int,
) -> Iterator[None]:
    slot_key = "gpu" if device.startswith("cuda") else "cpu"
    limit = max_gpu_concurrency if slot_key == "gpu" else max_cpu_concurrency
    with _CONCURRENCY_LOCK:
        active = _ACTIVE_SLOTS.get(slot_key, 0)
        if active >= limit:
            raise RuntimeError(
                f"Training {slot_key.upper()} concurrency limit ({limit}) reached for {device}."
            )
        _ACTIVE_SLOTS[slot_key] = active + 1
    try:
        yield
    finally:
        with _CONCURRENCY_LOCK:
            _ACTIVE_SLOTS[slot_key] = max(0, _ACTIVE_SLOTS.get(slot_key, 1) - 1)


def _trainer_executable() -> str:
    configured = (getattr(settings, "CRYSTAL_TRAINING_PYTHON", "") or "").strip()
    if not configured:
        return sys.executable
    candidate = Path(configured)
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        raise RuntimeError(f"Configured training interpreter is not executable: {configured}")
    return str(candidate)


def _directory_size_bytes(directory: Path) -> int:
    total = 0
    if not directory.exists():
        return 0
    for dirpath, _dirnames, filenames in os.walk(directory, followlinks=False):
        for filename in filenames:
            path = Path(dirpath) / filename
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
            except OSError:
                continue
    return total


def _process_group_rss_bytes(root_pid: int) -> int:
    """Best-effort RSS total for a subprocess process group on Linux."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return 0
    try:
        target_pgid = os.getpgid(root_pid)
    except OSError:
        return 0
    total_bytes = 0
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            if os.getpgid(pid) != target_pgid:
                continue
            status = (entry / "status").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) > 1 and parts[1].isdigit():
                    total_bytes += int(parts[1]) * 1024
                break
    return total_bytes


def _snapshot_bytes(storage: ObjectStorage, item: dict) -> bytes:
    content = storage.download_bytes_sync(item["storage_key"])
    if hashlib.sha256(content).hexdigest() != item["checksum"]:
        raise RuntimeError("Dataset snapshot checksum mismatch.")
    return content


def _write_snapshot(
    root: Path,
    manifest: dict,
    storage: ObjectStorage,
    *,
    max_input_bytes: int,
) -> Path:
    data_root = root / "data"
    for split in ("train", "validation", "test"):
        (data_root / split / "images").mkdir(parents=True)
        (data_root / split / "labels").mkdir(parents=True)
    classes = sorted(manifest.get("classes", []), key=lambda entry: entry["id"])
    manifest = dict(manifest)
    manifest["classes"] = classes
    total_bytes = 0
    for index, item in enumerate(manifest.get("items", [])):
        key = item["storage_key"]
        split = item["split"]
        image_bytes = _snapshot_bytes(storage, item)
        lines = [
            " ".join(str(annotation[key]) for key in ("class_id", "x", "y", "width", "height"))
            for annotation in item["annotations"]
        ]
        label_bytes = "\n".join(lines).encode("utf-8")
        total_bytes += len(image_bytes) + len(label_bytes)
        if total_bytes > max_input_bytes:
            raise ValueError("Dataset exceeds the training input byte limit.")
        image_path = data_root / split / "images" / f"{index:06d}{Path(key).suffix.lower()}"
        label_path = data_root / split / "labels" / f"{index:06d}.txt"
        image_path.write_bytes(image_bytes)
        label_path.write_bytes(label_bytes)
    data_yaml = root / "data.yaml"
    yaml_bytes = yaml.safe_dump(
        {
            "path": str(data_root),
            "train": "train/images",
            "val": "validation/images",
            "test": "test/images",
            "names": [entry["name"] for entry in classes],
        },
        sort_keys=False,
    ).encode("utf-8")
    if total_bytes + len(yaml_bytes) > max_input_bytes:
        raise ValueError("Dataset exceeds the training input byte limit.")
    data_yaml.write_bytes(yaml_bytes)
    return data_yaml


def _resolve_finetune_checkpoint(
    config: dict,
    storage: ObjectStorage,
    root: Path,
    *,
    max_bytes: int,
) -> Path | None:
    """Download and verify a retained source checkpoint for fine-tuning.

    Returns the local path to the verified checkpoint, or None for base training.
    The checkpoint is downloaded from object storage and its SHA-256 checksum is
    verified against the recorded value before being passed to the trainer.
    """
    packaged = root / "weights/source_checkpoint.pt"
    if (
        config.get("init_mode") == "finetune"
        and packaged.is_file()
        and not str(config["base_model"]).endswith(".pt")
    ):
        return source_checkpoint(config, root, packaged)
    content = source_bytes(config, storage.download_bytes_sync, max_bytes)
    if content is None:
        return None
    checkpoint_path = root / "source_checkpoint.pt"
    checkpoint_path.write_bytes(content)
    return checkpoint_path


def _start_training(  # noqa: PLR0913
    root: Path,
    data_yaml: Path,
    output_dir: Path,
    result_path: Path,
    config: dict,
    *,
    max_memory_bytes: int,
    finetune_checkpoint: Path | None = None,
) -> subprocess.Popen[bytes]:
    script = Path(__file__).with_name("local_trainer.py")
    trainer_python = _trainer_executable()
    config_dir = root / ".ultralytics"
    config_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONUNBUFFERED": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "TORCH_NUM_THREADS": "1",
        "YOLO_OFFLINE": "true",
        "ULTRALYTICS_OFFLINE": "true",
        "ULTRALYTICS_AUTOUPDATE": "false",
        "ULTRALYTICS_CONFIG_DIR": str(config_dir),
        "PYTHONHASHSEED": str(int(config["seed"])),
        "CRYSTAL_TRAINING_MAX_MEMORY_BYTES": str(int(max_memory_bytes)),
    }
    weights_dir = (getattr(settings, "CRYSTAL_TRAINING_WEIGHTS_DIR", "") or "").strip()
    if weights_dir:
        env["CRYSTAL_TRAINING_WEIGHTS_DIR"] = weights_dir
    if finetune_checkpoint is not None:
        env["CRYSTAL_SOURCE_CHECKPOINT"] = str(finetune_checkpoint)
    if config.get("base_model") in ANOMALY_BASE_MODELS:
        command = [
            trainer_python,
            "-I",
            str(root / "train_anomaly.py"),
            "--package",
            str(root),
            "--output",
            str(output_dir),
            "--result",
            str(result_path),
        ]
    elif config.get("base_model") in SUPERVISED_BASE_MODELS:
        command = [
            trainer_python,
            "-I",
            str(root / "train_supervised.py"),
            "--package",
            str(root),
            "--output",
            str(output_dir),
            "--result",
            str(result_path),
        ]
    else:
        command = [
            trainer_python,
            "-I",
            str(script),
            str(data_yaml),
            str(output_dir),
            str(result_path),
            json.dumps(config, sort_keys=True),
        ]
    if config.get("init_mode") == "finetune" and str(config["base_model"]).endswith(".pt"):
        command = sandbox_command(
            command,
            root,
            output_dir,
            {**env, "CRYSTAL_TRAINING_DEVICE": config["device"]},
            readonly=(script, script.with_name("checkpoint_io.py")),
        )
    return subprocess.Popen(  # noqa: S603 - fixed interpreter and local script
        command,
        cwd=str(root),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=True,
    )


def _signal_process_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        return
    except OSError:
        if sig == signal.SIGTERM:
            proc.terminate()
        else:
            proc.kill()


def _stop_training(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    _signal_process_group(proc, signal.SIGTERM)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _signal_process_group(proc, signal.SIGKILL)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _read_result_error(result_path: Path) -> str | None:
    if not result_path.is_file():
        return None
    try:
        if result_path.stat().st_size > _MAX_RESULT_BYTES:
            return None
        data = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and isinstance(data.get("error"), str) and data["error"].strip():
        return data["error"].strip()[:500]
    return None


def _read_result_payload(result_path: Path) -> dict:
    if not result_path.is_file():
        raise RuntimeError("Training subprocess did not produce a result payload.")
    if result_path.stat().st_size > _MAX_RESULT_BYTES:
        raise RuntimeError("Training result payload exceeded size limit.")
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("Training result payload is invalid.")
    return payload


def _wait_training(  # noqa: PLR0913
    proc: subprocess.Popen[bytes],
    result_path: Path,
    cancel_check: Callable[[], bool] | None,
    timeout_seconds: int,
    *,
    output_dir: Path | None = None,
    max_output_bytes: int | None = None,
    max_memory_bytes: int | None = None,
    max_log_bytes: int | None = None,
) -> tuple[dict, str, str]:
    per_stream_log_bytes = max(
        1, int((max_log_bytes or settings.CRYSTAL_TRAINING_MAX_LOG_BYTES) // 2)
    )
    stdout_capture = _BoundedLogCapture(proc.stdout, max_bytes=per_stream_log_bytes)
    stderr_capture = _BoundedLogCapture(proc.stderr, max_bytes=per_stream_log_bytes)
    deadline = time.monotonic() + timeout_seconds
    try:
        while proc.poll() is None:
            if cancel_check is not None and cancel_check():
                _stop_training(proc)
                raise RuntimeError("Training cancelled.")
            if time.monotonic() >= deadline:
                _stop_training(proc)
                raise TimeoutError("Training exceeded its configured timeout.")
            if (
                output_dir is not None
                and max_output_bytes is not None
                and _directory_size_bytes(output_dir) > max_output_bytes
            ):
                _stop_training(proc)
                raise RuntimeError("Training exceeded the output byte limit.")
            if (
                max_memory_bytes is not None
                and _process_group_rss_bytes(proc.pid) > max_memory_bytes
            ):
                _stop_training(proc)
                raise MemoryError("Training exceeded the memory limit.")
            time.sleep(_POLL_INTERVAL_SECONDS)
    finally:
        if proc.poll() is None:
            _stop_training(proc)
        stdout_capture.join(timeout=5.0)
        stderr_capture.join(timeout=5.0)

    stdout = stdout_capture.text()
    stderr = stderr_capture.text()
    if proc.returncode != 0:
        detail = _read_result_error(result_path)
        logger.error(
            "Training subprocess exited with code %d; stderr tail:\n%s",
            proc.returncode,
            stderr[-4000:],
            extra={"event": "training_subprocess_exit", "outcome": "failed"},
        )
        if detail:
            raise RuntimeError(f"Training subprocess failed: {detail}")
        raise RuntimeError("Training subprocess failed.")
    if (
        output_dir is not None
        and max_output_bytes is not None
        and _directory_size_bytes(output_dir) > max_output_bytes
    ):
        raise RuntimeError("Training exceeded the output byte limit.")
    return _read_result_payload(result_path), stdout, stderr


def _resolve_export_path(output_dir: Path, raw_onnx_path: str, *, max_output_bytes: int) -> Path:
    if not isinstance(raw_onnx_path, str) or not raw_onnx_path or "\x00" in raw_onnx_path:
        raise RuntimeError("Training export path is invalid.")
    output_root = output_dir.resolve()
    candidate = Path(raw_onnx_path)
    if not candidate.is_absolute():
        candidate = output_root / candidate
    resolved = candidate.resolve()
    if output_root not in resolved.parents:
        raise RuntimeError("Training export path escapes the job directory.")
    if not resolved.is_file():
        raise RuntimeError("Training export artifact is missing.")
    size = resolved.stat().st_size
    if size <= 0:
        raise RuntimeError("Training export artifact is empty.")
    if size > max_output_bytes:
        raise RuntimeError("Training export artifact exceeds the output byte limit.")
    return resolved


def _publish_export(  # noqa: PLR0913
    storage: ObjectStorage,
    job_id: str,
    dataset_version: object,
    payload: dict,
    stdout: str,
    stderr: str,
    *,
    output_dir: Path,
    max_output_bytes: int,
    attempt_count: int | None = None,
) -> TrainingProviderResult:
    onnx_path = _resolve_export_path(
        output_dir,
        payload.get("onnx_path", ""),
        max_output_bytes=max_output_bytes,
    )
    onnx_bytes = onnx_path.read_bytes()
    if attempt_count is None:
        storage_key = f"crystal/training/{job_id}/model.onnx"
    else:
        storage_key = f"crystal/training/{job_id}/attempt-{attempt_count}/model.onnx"
    storage.upload_bytes_sync(
        object_key=storage_key, body=onnx_bytes, content_type="application/octet-stream"
    )
    checkpoint = output_dir / "source.pt"
    retained = {}
    if checkpoint.is_file():
        checkpoint_key = storage_key.removesuffix(".onnx") + "-checkpoint.pt"
        try:
            checkpoint = _resolve_export_path(
                output_dir, str(checkpoint), max_output_bytes=max_output_bytes
            )
            content = checkpoint.read_bytes()
            storage.upload_bytes_sync(
                object_key=checkpoint_key, body=content, content_type="application/octet-stream"
            )
        except Exception:
            storage.delete_object_sync(storage_key)
            storage.delete_object_sync(checkpoint_key)
            raise
        retained = {
            "storage_key": checkpoint_key,
            "checksum": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
        }
    # Also retain the last checkpoint for resumability (Phase 3).
    last_checkpoint = output_dir / "last.pt"
    resumable = {}
    if last_checkpoint.is_file():
        resumable_key = storage_key.removesuffix(".onnx") + "-last.pt"
        try:
            last_checkpoint = _resolve_export_path(
                output_dir, str(last_checkpoint), max_output_bytes=max_output_bytes
            )
            last_content = last_checkpoint.read_bytes()
            storage.upload_bytes_sync(
                object_key=resumable_key,
                body=last_content,
                content_type="application/octet-stream",
            )
            resumable = {
                "storage_key": resumable_key,
                "checksum": hashlib.sha256(last_content).hexdigest(),
                "size_bytes": len(last_content),
            }
        except Exception:
            storage.delete_object_sync(storage_key)
            storage.delete_object_sync(resumable_key)
            if retained:
                storage.delete_object_sync(retained["storage_key"])
            raise
    del stdout, stderr
    metrics = payload["metrics"]
    return TrainingProviderResult(
        metrics=metrics,
        logs=["Local training completed and the ONNX export was stored."],
        portable_export={
            "format": "onnx",
            "dataset_version_checksum": getattr(dataset_version, "checksum", None),
            "seed": payload["seed"],
            "dependencies": payload["dependencies"],
            "evaluation": metrics,
            "metadata": payload.get("metadata"),
            "checkpoint": retained,
            "resumable_checkpoint": resumable,
            "pytorch_evaluation": metrics.get("pytorch_test"),
            "onnx_evaluation": metrics.get("onnx_test"),
        },
        export_checksum=hashlib.sha256(onnx_bytes).hexdigest(),
        export_storage_key=storage_key,
    )


class LocalTrainingProvider:
    name = "local"

    def execute(  # noqa: PLR0913
        self,
        *,
        job_id: str,
        dataset_version: CrystalDatasetVersion,
        config: dict,
        cancel_check: Callable[[], bool] | None = None,
        timeout_seconds: int = 1800,
        max_items: int = 10000,
        max_input_bytes: int | None = None,
        max_output_bytes: int | None = None,
        max_memory_bytes: int | None = None,
        max_log_bytes: int | None = None,
        max_cpu_concurrency: int | None = None,
        max_gpu_concurrency: int | None = None,
        attempt_count: int | None = None,
    ) -> TrainingProviderResult:
        config = ValidatedTrainingConfig.model_validate(config).model_dump(mode="json")
        manifest = getattr(dataset_version, "manifest_json", {})
        if len(manifest.get("items", [])) > max_items:
            raise ValueError("Dataset exceeds the training item limit.")
        input_limit = max_input_bytes or settings.CRYSTAL_TRAINING_MAX_INPUT_BYTES
        output_limit = max_output_bytes or settings.CRYSTAL_TRAINING_MAX_OUTPUT_BYTES
        memory_limit = max_memory_bytes or settings.CRYSTAL_TRAINING_MAX_MEMORY_BYTES
        log_limit = max_log_bytes or settings.CRYSTAL_TRAINING_MAX_LOG_BYTES
        cpu_limit = max_cpu_concurrency or settings.CRYSTAL_TRAINING_CPU_CONCURRENCY
        gpu_limit = max_gpu_concurrency or settings.CRYSTAL_TRAINING_GPU_CONCURRENCY
        storage = ObjectStorage()
        with (
            _acquire_device_slot(
                config["device"],
                max_cpu_concurrency=cpu_limit,
                max_gpu_concurrency=gpu_limit,
            ),
            tempfile.TemporaryDirectory(prefix=f"crystal-training-{job_id}-") as tmp,
        ):
            root = Path(tmp)
            output_dir = root / "output"
            output_dir.mkdir(parents=True)
            result_path = root / "result.json"
            if manifest.get("task_type") == "anomaly":
                from backend.modules.crystal.training.anomaly_package import anomaly_package  # noqa: PLC0415

                package = anomaly_package(dataset_version, config, storage)
                if len(package) > input_limit:
                    raise ValueError("Anomaly package exceeds training input byte limit.")
                with zipfile.ZipFile(io.BytesIO(package)) as archive:
                    archive.extractall(root)
                data_yaml = root / "manifest.json"
            elif manifest.get("task_type") in {"classification", "semantic_segmentation"}:
                from backend.modules.crystal.training.supervised_package import (  # noqa: PLC0415
                    supervised_package,
                )

                package = supervised_package(dataset_version, config, storage)
                if len(package) > input_limit:
                    raise ValueError("Supervised package exceeds training input byte limit.")
                with zipfile.ZipFile(io.BytesIO(package)) as archive:
                    archive.extractall(root)
                data_yaml = root / "manifest.json"
            else:
                data_yaml = _write_snapshot(root, manifest, storage, max_input_bytes=input_limit)
            finetune_checkpoint = _resolve_finetune_checkpoint(
                config,
                storage,
                root,
                max_bytes=settings.STORAGE_MAX_OBJECT_BYTES,
            )
            proc = _start_training(
                root,
                data_yaml,
                output_dir,
                result_path,
                config,
                max_memory_bytes=memory_limit,
                finetune_checkpoint=finetune_checkpoint,
            )
            logger.info(
                "Training subprocess started job_id=%s pid=%d base_model=%s device=%s epochs=%d",
                job_id,
                proc.pid,
                config.get("base_model"),
                config.get("device"),
                config.get("epochs"),
                extra={"event": "training_subprocess_started", "job_id": job_id},
            )
            subprocess_started = time.monotonic()
            try:
                payload, stdout, stderr = _wait_training(
                    proc,
                    result_path,
                    cancel_check,
                    timeout_seconds,
                    output_dir=output_dir,
                    max_output_bytes=output_limit,
                    max_memory_bytes=memory_limit,
                    max_log_bytes=log_limit,
                )
            except Exception:
                logger.exception(
                    "Training subprocess failed job_id=%s pid=%d",
                    job_id,
                    proc.pid,
                    extra={
                        "event": "training_subprocess_failed",
                        "job_id": job_id,
                        "duration_ms": round((time.monotonic() - subprocess_started) * 1000, 1),
                    },
                )
                raise
            logger.info(
                "Training subprocess completed job_id=%s pid=%d",
                job_id,
                proc.pid,
                extra={
                    "event": "training_subprocess_completed",
                    "job_id": job_id,
                    "outcome": "success",
                    "duration_ms": round((time.monotonic() - subprocess_started) * 1000, 1),
                },
            )
            return _publish_export(
                storage,
                job_id,
                dataset_version,
                payload,
                stdout,
                stderr,
                output_dir=output_dir,
                max_output_bytes=output_limit,
                attempt_count=attempt_count,
            )


def _read_bounded_package(package: IO[bytes]) -> bytes:
    if package.tell() > settings.STORAGE_MAX_OBJECT_BYTES:
        raise ValueError("External training package exceeds the object storage limit.")
    package.seek(0)
    return package.read(settings.STORAGE_MAX_OBJECT_BYTES + 1)


class ExternalTrainingProvider:
    name = "external"

    def execute(  # noqa: PLR0915 - provider packages task-specific immutable datasets
        self,
        *,
        job_id: str,
        dataset_version: CrystalDatasetVersion,
        config: dict,
        max_items: int = 10000,
    ) -> TrainingProviderResult:
        config = ValidatedTrainingConfig.model_validate(config).model_dump(mode="json")
        manifest = getattr(dataset_version, "manifest_json", {})
        if len(manifest.get("items", [])) > max_items:
            raise ValueError("Dataset exceeds the training item limit.")
        if manifest.get("task_type") == "anomaly":
            from backend.modules.crystal.training.anomaly_package import anomaly_package  # noqa: PLC0415

            storage = ObjectStorage()
            package = anomaly_package(dataset_version, config, storage)
            key = f"crystal/training/{job_id}/external-import.zip"
            storage.upload_bytes_sync(object_key=key, body=package, content_type="application/zip")
            return TrainingProviderResult(
                metrics={"held_out_evaluation": None, "accuracy_claim": "not_measured"},
                logs=["Waiting for measured anomaly ONNX artifact, evaluation and metadata."],
                portable_export={
                    "workflow": "external_import",
                    "task": "anomaly",
                    "package_format": "crystal-external-training-v1",
                    "dataset_version_checksum": getattr(dataset_version, "checksum", None),
                    "config": config,
                },
                export_checksum=hashlib.sha256(package).hexdigest(),
                export_storage_key=key,
            )
        if manifest.get("task_type") in {"classification", "semantic_segmentation"}:
            from backend.modules.crystal.training.supervised_package import (  # noqa: PLC0415
                supervised_package,
            )

            storage = ObjectStorage()
            package = supervised_package(dataset_version, config, storage)
            key = f"crystal/training/{job_id}/external-import.zip"
            storage.upload_bytes_sync(object_key=key, body=package, content_type="application/zip")
            return TrainingProviderResult(
                metrics={"held_out_evaluation": None, "accuracy_claim": "not_measured"},
                logs=["Waiting for measured supervised ONNX artifact and metadata."],
                portable_export={
                    "workflow": "external_import",
                    "task": manifest["task_type"],
                    "package_format": "crystal-supervised-training-v1",
                    "dataset_version_checksum": getattr(dataset_version, "checksum", None),
                    "config": config,
                },
                export_checksum=hashlib.sha256(package).hexdigest(),
                export_storage_key=key,
            )
        classes = sorted(manifest.get("classes", []), key=lambda entry: entry["id"])
        manifest = dict(manifest)
        manifest["classes"] = classes
        portable_export = {
            "workflow": "external_import",
            "package_format": "crystal-external-training-v1",
            "job_id": job_id,
            "instructions": (
                "Train with the included immutable dataset manifest, validate a held-out "
                "test split, and upload the ONNX artifact plus measured evaluation "
                "through the authenticated import endpoint."
            ),
            "dataset_version_checksum": getattr(dataset_version, "checksum", None),
            "seed": config.get("seed", 42),
            "config": config,
            "dataset_manifest": manifest,
        }
        package_payload = {
            "job_id": job_id,
            "dataset_version_checksum": getattr(dataset_version, "checksum", None),
            "seed": config.get("seed", 42),
            "config": {
                key: value
                for key, value in config.items()
                if key not in {"credential", "credentials", "api_key", "token", "secret"}
            },
            "dataset_manifest": manifest,
        }
        encoded_manifest = json.dumps(
            package_payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        training_source = training_source_dir()
        storage = ObjectStorage()
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b") as package:
            total_input_bytes = 0
            checksums: dict[str, str] = {}
            with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                names = [entry["name"] for entry in classes]
                data_yaml = yaml.safe_dump(
                    {
                        "path": "dataset",
                        "train": "train/images",
                        "val": "validation/images",
                        "test": "test/images",
                        "names": names,
                    },
                    sort_keys=False,
                ).encode()
                for name, content in (
                    (
                        "train_external_detection.py",
                        Path(__file__).with_name("external_runner.py").read_bytes(),
                    ),
                    ("training_core.py", Path(__file__).with_name("local_trainer.py").read_bytes()),
                    ("checkpoint_io.py", Path(__file__).with_name("checkpoint_io.py").read_bytes()),
                    ("manifest.json", encoded_manifest),
                    (
                        "dataset-manifest.json",
                        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode(),
                    ),
                    ("data.yaml", data_yaml),
                    (
                        "README.txt",
                        (
                            b"CrystalAI external training package\n"
                            b"Install uv, then run: uv sync --frozen --project .\n"
                            b"Verify the ZIP checksum against the authenticated export response.\n"
                            b"Extract privately. Run: uv run --project . python "
                            b"train_external_detection.py --verify-only\n"
                            b"Then: uv run --project . python train_external_detection.py "
                            b"--weights /weights/yolo11n.pt --output /output\n"
                            b"Upload evaluation.json and ONNX. Retain evaluation-report.json.\n"
                            b"External metrics require independent Crystal evaluation.\n"
                            b"Import the trained ONNX artifact and held-out metrics with the "
                            b"authenticated training import endpoint.\n"
                        ),
                    ),
                    (
                        "pyproject.toml",
                        (training_source / "pyproject.toml").read_bytes(),
                    ),
                    (
                        "uv.lock",
                        (training_source / "uv.lock").read_bytes(),
                    ),
                ):
                    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o600 << 16
                    checksums[name] = hashlib.sha256(content).hexdigest()
                    archive.writestr(info, content)
                for index, item in enumerate(manifest.get("items", [])):
                    split = item["split"]
                    suffix = Path(item["storage_key"]).suffix.lower()
                    image_name = f"dataset/{split}/images/{index:06d}{suffix}"
                    label_name = f"dataset/{split}/labels/{index:06d}.txt"
                    labels = "\n".join(
                        " ".join(
                            str(annotation[key])
                            for key in ("class_id", "x", "y", "width", "height")
                        )
                        for annotation in item["annotations"]
                    ).encode()
                    image_bytes = _snapshot_bytes(storage, item)
                    total_input_bytes += len(image_bytes) + len(labels)
                    if total_input_bytes > settings.CRYSTAL_TRAINING_MAX_INPUT_BYTES:
                        raise ValueError("External training package exceeds the input data limit.")
                    for name, content in (
                        (image_name, image_bytes),
                        (label_name, labels),
                    ):
                        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                        info.compress_type = zipfile.ZIP_DEFLATED
                        info.external_attr = 0o600 << 16
                        checksums[name] = hashlib.sha256(content).hexdigest()
                        archive.writestr(info, content)
                checkpoint = source_bytes(
                    config, storage.download_bytes_sync, settings.CRYSTAL_TRAINING_MAX_INPUT_BYTES
                )
                if checkpoint is not None:
                    total_input_bytes += len(checkpoint)
                    if total_input_bytes > settings.CRYSTAL_TRAINING_MAX_INPUT_BYTES:
                        raise ValueError(
                            "Dataset and source checkpoint exceed the input byte limit."
                        )
                    name = "weights/source_checkpoint.pt"
                    archive.writestr(name, checkpoint)
                    checksums[name] = hashlib.sha256(checkpoint).hexdigest()
                info = zipfile.ZipInfo("checksums.json", date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                archive.writestr(info, json.dumps(checksums, sort_keys=True).encode())
            package_bytes = _read_bounded_package(package)
            package.close()
        storage_key = f"crystal/training/{job_id}/external-import.zip"
        storage.upload_bytes_sync(
            object_key=storage_key,
            body=package_bytes,
            content_type="application/zip",
        )
        return TrainingProviderResult(
            metrics={"held_out_evaluation": None, "accuracy_claim": "not_measured"},
            logs=["Waiting for manually imported and measured ONNX artifact."],
            portable_export=portable_export,
            export_checksum=hashlib.sha256(package_bytes).hexdigest(),
            export_storage_key=storage_key,
        )


# Remote providers deliberately reuse the existing external import workflow.
# Submission is not evidence of completed training or measured evaluation.


def _remote_package(job_id, dataset_version, config, max_items):
    result = ExternalTrainingProvider().execute(
        job_id=job_id, dataset_version=dataset_version, config=config, max_items=max_items
    )
    storage = ObjectStorage()
    if result.export_storage_key is None or result.export_checksum is None:
        raise RuntimeError("Remote training package is missing storage metadata.")
    content = storage.download_bytes_sync(result.export_storage_key)
    if hashlib.sha256(content).hexdigest() != result.export_checksum:
        raise RuntimeError("Remote package checksum mismatch.")
    weight = None
    weight_name = config["base_model"]
    if (
        config.get("init_mode", "base") == "base"
        and config["base_model"] not in ANOMALY_BASE_MODELS | SUPERVISED_BASE_MODELS
    ):
        weight_dir = Path(settings.CRYSTAL_TRAINING_WEIGHTS_DIR).resolve()
        weight = (weight_dir / config["base_model"]).resolve()
        if weight_dir not in weight.parents or not weight.is_file() or weight.is_symlink():
            raise RuntimeError("The approved base weight is unavailable for remote training.")
        weight = weight.read_bytes()
    content = _package_remote_weight(content, weight, weight_name, config["base_model"])
    if len(content) > settings.STORAGE_MAX_OBJECT_BYTES:
        raise RuntimeError("Remote training package exceeds the object storage limit.")
    storage.upload_bytes_sync(
        object_key=result.export_storage_key, body=content, content_type="application/zip"
    )
    result = TrainingProviderResult(
        metrics=result.metrics,
        logs=result.logs,
        portable_export=result.portable_export,
        export_checksum=hashlib.sha256(content).hexdigest(),
        export_storage_key=result.export_storage_key,
    )
    return result, content


def _package_remote_weight(
    content: bytes, weight_content: bytes | None, weight_name: str, base_model: str
) -> bytes:
    if base_model not in APPROVED_BASE_MODELS:
        raise RuntimeError("The remote training base model is not approved.")
    checksums: dict[str, str] = {}
    output = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as source,
        zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive,
    ):
        for member in source.infolist():
            if member.filename == "checksums.json":
                continue
            data = source.read(member.filename)
            info = zipfile.ZipInfo(member.filename, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, data)
            checksums[member.filename] = hashlib.sha256(data).hexdigest()
        files = {"remote_train.py": Path(__file__).with_name("remote_train.py").read_bytes()}
        if weight_content is not None:
            files[f"weights/{weight_name}"] = weight_content
        for name, data in files.items():
            archive.writestr(name, data)
            checksums[name] = hashlib.sha256(data).hexdigest()
        archive.writestr("checksums.json", json.dumps(checksums, sort_keys=True).encode())
    return output.getvalue()


_REMOTE_RUNNER = r"""
import hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, zipfile

def run(package, expected, output, weights):
    package = pathlib.Path(package)
    if hashlib.sha256(package.read_bytes()).hexdigest() != expected:
        raise RuntimeError('Package checksum mismatch')
    root = pathlib.Path(tempfile.mkdtemp(prefix='crystal-remote-package-'))
    with zipfile.ZipFile(package) as archive:
        for member in archive.infolist():
            target = (root / member.filename).resolve()
            is_symlink = (member.external_attr >> 16) & 0o170000 == 0o120000
            if root.resolve() not in target.parents or is_symlink:
                raise RuntimeError('Unsafe archive member')
        archive.extractall(root)
    output = pathlib.Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    config_path = root / 'training-config.json'
    if config_path.exists():
        config = json.loads(config_path.read_text())['config']
    else:
        config = json.loads((root / 'manifest.json').read_text())['config']
    if config.get('device', 'cpu').startswith('cuda'):
        os.environ.update(HF_HUB_OFFLINE='0', TRANSFORMERS_OFFLINE='0')
        import tomllib
        project = tomllib.loads((root / 'pyproject.toml').read_text())['project']
        dependencies = project['dependencies']
        # Preserve the CUDA torch/torchvision supplied by the hosted runtime.
        dependencies = [dep for dep in dependencies
                        if not dep.startswith(('torch>', 'torch=', 'torchvision'))]
        subprocess.run([sys.executable, '-m', 'pip', 'install', *dependencies], check=True)
        runner = root / 'remote_train.py'
        if not runner.is_file():
            raise RuntimeError('GPU runner is missing from package')
        subprocess.run([sys.executable, str(runner), '--package', str(root),
                        '--output', str(output), '--device', config['device']],
                       check=True)
        return
    uv = shutil.which('uv')
    if uv is None:
        subprocess.run([sys.executable, '-m', 'pip', 'install', 'uv==0.14.0'], check=True)
        uv = shutil.which('uv')
    if uv is None:
        raise RuntimeError('uv could not be installed in the remote environment')
    subprocess.run([uv, 'sync', '--frozen', '--project', str(root)], check=True)
    weights_path = pathlib.Path(weights).resolve() if weights else pathlib.Path()
    if not weights_path.is_file():
        weights_path = root / 'weights' / config.get('base_model', '')
    if (root / 'train_anomaly.py').exists():
        cmd = [
            sys.executable, str(root / 'train_anomaly.py'),
            '--package', str(root), '--output', str(output),
            '--result', str(output / 'result.json'),
        ]
    elif (root / 'train_supervised.py').exists():
        cmd = [
            sys.executable, str(root / 'train_supervised.py'),
            '--package', str(root), '--output', str(output),
            '--result', str(output / 'result.json'),
        ]
    else:
        subprocess.run(
            [
                uv,
                "run",
                "--frozen",
                "--project",
                str(root),
                "python",
                "train_external_detection.py",
                "--verify-only",
            ],
            cwd=root,
            check=True,
        )
        cmd = [
            sys.executable, 'train_external_detection.py',
            '--weights', str(weights_path.resolve()),
            '--output', str(output),
        ]
    if cmd[0] == sys.executable:
        cmd = [uv, 'run', '--frozen', '--project', str(root), 'python', *cmd[1:]]
    subprocess.run(cmd, cwd=root, check=True)
"""


def _remote_weights(config: dict | None = None) -> str:
    # For fine-tuning, the source checkpoint is packaged as weights/source_checkpoint.pt
    if config and config.get("init_mode") == "finetune":
        return "/weights/source_checkpoint.pt"
    # Explicit server-managed path in the remote environment; never credentials.
    return str(getattr(settings, "CRYSTAL_REMOTE_WEIGHTS_PATH", ""))


def _notebook_cell(kind: str, source: str) -> dict:
    entry = {"cell_type": kind, "metadata": {}, "source": source.splitlines(keepends=True)}
    if kind == "code":
        entry.update(execution_count=None, outputs=[])
    return entry


class ColabTrainingProvider:
    name = "colab"

    def execute(self, *, job_id, dataset_version, config, max_items=10000):
        if config.get("device") != "cuda:0":
            raise ValueError("Colab requires a GPU.")
        result, _content = _remote_package(job_id, dataset_version, config, max_items)
        output_dir = hashlib.sha256(str(job_id).encode()).hexdigest()[:16]
        cells = [
            _notebook_cell(
                "markdown",
                "# CrystalAI remote training\n"
                "Select a GPU runtime for CUDA jobs. Upload the matching external training ZIP and "
                "run the cell to install dependencies for the selected device. The ZIP "
                "contains the approved pretrained weights when the task needs them. "
                "Outputs must be imported through "
                "CrystalAI's authenticated external import workflow.",
            ),
            _notebook_cell(
                "code",
                "from google.colab import drive\n"
                "drive.mount('/content/drive')\n"
                f"PACKAGE = '/content/drive/MyDrive/crystalAI/external-import.zip'\n"
                f"OUTPUT = '/content/drive/MyDrive/crystalAI/{output_dir}'\n"
                f"WEIGHTS = {_remote_weights(config)!r}",
            ),
            _notebook_cell(
                "code",
                _REMOTE_RUNNER + f"\nrun(PACKAGE, {result.export_checksum!r}, OUTPUT, WEIGHTS)",
            ),
        ]
        notebook = {
            "nbformat": 4,
            "nbformat_minor": 4,
            "metadata": {
                "kernelspec": {
                    "name": "python3",
                    "display_name": "Python 3",
                    "language": "python",
                },
                "accelerator": "GPU" if config["device"].startswith("cuda") else "CPU",
            },
            "cells": cells,
        }
        notebook_bytes = json.dumps(notebook).encode()
        key = f"crystal/training/{job_id}/train-colab.ipynb"
        ObjectStorage().upload_bytes_sync(
            object_key=key,
            body=notebook_bytes,
            content_type="application/x-ipynb+json",
        )
        return TrainingProviderResult(
            metrics=result.metrics,
            logs=["Colab notebook prepared; user execution and artifact import required."],
            portable_export={
                **result.portable_export,
                "provider": self.name,
                "remote_state": "awaiting_user_action",
                "notebook_storage_key": key,
                "notebook_checksum": hashlib.sha256(notebook_bytes).hexdigest(),
            },
            export_checksum=result.export_checksum,
            export_storage_key=result.export_storage_key,
        )


class KaggleTrainingProvider:
    name = "kaggle"

    @staticmethod
    def _cli(*args: str) -> str:
        # Authentication is inherited from the backend service account environment.
        executable = shutil.which("kaggle")
        if executable is None:
            raise RuntimeError("Install the Kaggle CLI in the backend environment.")
        env = dict(os.environ)
        token = (getattr(settings, "KAGGLE_API_TOKEN", "") or "").strip()
        if token:
            env["KAGGLE_API_TOKEN"] = token
        try:
            proc = subprocess.run(  # noqa: S603 - fixed CLI, validated arguments
                [executable, *args],
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Kaggle command timed out.") from exc
        if proc.returncode:
            raise RuntimeError(
                "Kaggle command failed; inspect provider configuration and remote resources."
            )
        return proc.stdout

    @staticmethod
    def _cached_username() -> str:
        for cache in (
            Path.home() / ".kaggle" / "access_token_cache.json",
            Path.home() / ".config" / "kaggle" / "access_token_cache.json",
        ):
            try:
                payload = json.loads(cache.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            username = payload.get("username", "")
            if isinstance(username, str) and username:
                return username
        return ""

    @classmethod
    def _username(cls) -> str:
        configured = (getattr(settings, "CRYSTAL_KAGGLE_USERNAME", "") or "").strip()
        if configured:
            return configured
        username = cls._cached_username()
        if username:
            return username
        raise RuntimeError(
            "Kaggle username is unknown. Set CRYSTAL_KAGGLE_USERNAME or log in with the Kaggle CLI."
        )

    def get_job_status(self, remote_id: str) -> str:
        return self._cli("kernels", "status", remote_id).strip()

    def download_artifacts(self, remote_id: str, destination) -> Path:
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        self._cli("kernels", "output", remote_id, "-p", str(destination))
        if _directory_size_bytes(destination) > settings.CRYSTAL_TRAINING_MAX_OUTPUT_BYTES:
            raise RuntimeError("Remote artifacts exceed output limit.")
        return destination

    def _wait_dataset_ready(self, remote_id: str) -> None:
        # Dataset publication is asynchronous; wait until the official status reports ready.
        deadline = time.monotonic() + 600
        while True:
            status = self._cli("datasets", "status", remote_id).lower()
            if "ready" in status:
                return
            if "error" in status or "failed" in status or time.monotonic() >= deadline:
                raise RuntimeError(f"Kaggle dataset not ready: {remote_id}")
            time.sleep(10)

    def execute(self, *, job_id, dataset_version, config, max_items=10000):
        if config.get("device") != "cuda:0":
            raise ValueError("Kaggle requires a GPU.")
        username = self._username()
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", username):
            raise RuntimeError("Configure CRYSTAL_KAGGLE_USERNAME.")
        result, content = _remote_package(job_id, dataset_version, config, max_items)
        if result.export_checksum is None:
            raise RuntimeError("Remote training package is missing its checksum.")
        digest = hashlib.sha256((str(job_id) + result.export_checksum).encode()).hexdigest()
        slug = f"crystal-{digest[:24]}"
        remote_id = f"{username}/{slug}"
        with tempfile.TemporaryDirectory(prefix="crystal-kaggle-") as tmp:
            root = Path(tmp)
            data = root / "data"
            kernel = root / "kernel"
            data.mkdir()
            kernel.mkdir()
            (data / "package.zip").write_bytes(content)
            (data / "dataset-metadata.json").write_text(
                json.dumps({"title": slug, "id": remote_id, "licenses": [{"name": "other"}]})
            )
            # Private by default; never pass --public.
            self._cli("datasets", "create", "-p", str(data))
            self._wait_dataset_ready(remote_id)
            script = (
                _REMOTE_RUNNER + f"\nrun({f'/kaggle/input/{slug}/package.zip'!r}, "
                f"{result.export_checksum!r}, '/kaggle/working/output', "
                f"{_remote_weights(config)!r})\n"
            )
            (kernel / "train.py").write_text(script)
            (kernel / "kernel-metadata.json").write_text(
                json.dumps(
                    {
                        "id": remote_id,
                        "title": slug,
                        "code_file": "train.py",
                        "language": "python",
                        "kernel_type": "script",
                        "is_private": True,
                        "enable_gpu": config["device"].startswith("cuda"),
                        "enable_tpu": False,
                        "enable_internet": True,
                        "dataset_sources": [remote_id],
                        "competition_sources": [],
                        "kernel_sources": [],
                    }
                )
            )
            self._cli("kernels", "push", "-p", str(kernel))
        return TrainingProviderResult(
            metrics=result.metrics,
            logs=[
                "Kaggle submission accepted; remote completion and independent "
                "artifact evaluation required."
            ],
            portable_export={
                **result.portable_export,
                "provider": self.name,
                "remote_state": "submitted",
                "remote_id": remote_id,
                "remote_dataset_id": remote_id,
            },
            export_checksum=result.export_checksum,
            export_storage_key=result.export_storage_key,
        )


def get_training_provider(name: str) -> TrainingProvider:
    providers = {
        "external": ExternalTrainingProvider,
        "local": LocalTrainingProvider,
        "kaggle": KaggleTrainingProvider,
        "colab": ColabTrainingProvider,
    }
    if name not in providers:
        raise ValueError(f"Unsupported training provider: {name}")
    return providers[name]()
