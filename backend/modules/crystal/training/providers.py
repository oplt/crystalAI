from __future__ import annotations

import hashlib
import io
import json
import os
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
from backend.modules.crystal.training.schemas import ANOMALY_BASE_MODELS, ValidatedTrainingConfig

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


def _start_training(
    root: Path,
    data_yaml: Path,
    output_dir: Path,
    result_path: Path,
    config: dict,
    *,
    max_memory_bytes: int,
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
    command = (
        [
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
        if config.get("base_model") in ANOMALY_BASE_MODELS
        else [
            trainer_python,
            "-I",
            str(script),
            str(data_yaml),
            str(output_dir),
            str(result_path),
            json.dumps(config, sort_keys=True),
        ]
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
        dataset_version: object,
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
            else:
                data_yaml = _write_snapshot(root, manifest, storage, max_input_bytes=input_limit)
            proc = _start_training(
                root,
                data_yaml,
                output_dir,
                result_path,
                config,
                max_memory_bytes=memory_limit,
            )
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

    def execute(
        self, *, job_id: str, dataset_version: object, config: dict, max_items: int = 10000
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
                            b"Verify the ZIP checksum against the authenticated export response.\n"
                            b"Extract privately. Use the locked crystal-training environment.\n"
                            b"python train_external_detection.py --verify-only\n"
                            b"python train_external_detection.py --weights /weights/yolo11n.pt "
                            b"--output /output\n"
                            b"Upload evaluation.json and ONNX. Retain evaluation-report.json.\n"
                            b"External metrics require independent Crystal evaluation.\n"
                            b"Import the trained ONNX artifact and held-out metrics with the "
                            b"authenticated training import endpoint.\n"
                        ),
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


def get_training_provider(name: str) -> TrainingProvider:
    if name == "external":
        return ExternalTrainingProvider()
    if name == "local":
        return LocalTrainingProvider()
    raise ValueError(f"Unsupported training provider: {name}")
