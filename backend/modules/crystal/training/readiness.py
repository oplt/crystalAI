"""Short-lived training capability evidence published by the AI batch worker."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any

import redis

from backend.core.config import settings
from backend.core.observability.worker_health import WORKER_HEALTH_TTL_SECONDS
from backend.modules.crystal.training.anomaly_package import training_source_dir
from backend.modules.crystal.training.schemas import APPROVED_BASE_MODELS, SUPERVISED_BASE_MODELS

_PREFIX = "ga:worker:training:"
_probe_cache: tuple[float, dict[str, Any]] | None = None
_PROBE = """
import json
import torch, ultralytics, onnx, onnxruntime, onnxslim, cv2
devices = ['cpu'] + [f'cuda:{i}' for i in range(min(4, torch.cuda.device_count()))]
print(json.dumps({'devices': devices}))
"""


def _redis():
    return redis.Redis.from_url(
        settings.REDIS_URL, decode_responses=True, socket_timeout=1, socket_connect_timeout=1
    )


def _probe_trainer() -> dict[str, Any]:
    global _probe_cache  # noqa: PLW0603 - worker-local bounded probe cache
    if _probe_cache is not None and monotonic() - _probe_cache[0] < WORKER_HEALTH_TTL_SECONDS:
        return _probe_cache[1]
    result: dict[str, Any] = {}
    executable = settings.CRYSTAL_TRAINING_PYTHON.strip()
    weights = settings.CRYSTAL_TRAINING_WEIGHTS_DIR.strip()
    try:
        if executable and Path(executable).is_file():
            probe = subprocess.run(  # noqa: S603 - operator-configured interpreter, fixed code
                [executable, "-I", "-c", _PROBE],
                capture_output=True,
                timeout=15,
                check=True,
            )
            devices = json.loads(probe.stdout.splitlines()[-1])["devices"]
            models = [
                name
                for name in sorted(APPROVED_BASE_MODELS)
                if weights
                and name.endswith(".pt")
                and (Path(weights) / name).is_file()
                and (Path(weights) / name).stat().st_size > 0
            ]
            source = training_source_dir()
            if all(
                (source / name).is_file()
                for name in (
                    "exporters/anomaly.py",
                    "exporters/calibration.py",
                    "scripts/train_external_anomaly.py",
                )
            ):
                models.append("crystal_conv_autoencoder")
                cache = Path(os.environ.get("XDG_CACHE_HOME", "/opt/crystal-training/cache"))
                if (source / "exporters/anomalib_adapter.py").is_file() and (
                    cache / "anomalib-models-ready"
                ).is_file():
                    models.extend(("efficientad", "patchcore"))
            source = training_source_dir()
            if Path(__file__).with_name("supervised_runner.py").is_file():
                models.extend(sorted(SUPERVISED_BASE_MODELS))
            if models:
                result = {"base_models": models, "devices": devices}
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        result = {}
    _probe_cache = (monotonic(), result)
    return result


def publish_training_readiness(*, hostname: str, queues: tuple[str, ...]) -> None:
    if settings.CELERY_AI_BATCH_QUEUE not in queues:
        return
    evidence = _probe_trainer()
    with _redis() as client:
        key = f"{_PREFIX}{hostname}"
        if not evidence:
            client.delete(key)
            return
        client.set(
            key,
            json.dumps(
                {
                    **evidence,
                    "queue": settings.CELERY_AI_BATCH_QUEUE,
                    "seen_at": datetime.now(UTC).isoformat(),
                }
            ),
            ex=WORKER_HEALTH_TTL_SECONDS,
        )


def clear_training_readiness(hostname: str) -> None:
    with _redis() as client:
        client.delete(f"{_PREFIX}{hostname}")


def ready_training_workers() -> list[dict[str, Any]]:
    workers = []
    try:
        with _redis() as client:
            for key in client.scan_iter(match=f"{_PREFIX}*", count=100):
                payload = client.get(key)
                if payload is None:
                    continue
                try:
                    value = json.loads(payload)
                    age = (
                        datetime.now(UTC) - datetime.fromisoformat(value["seen_at"])
                    ).total_seconds()
                    if (
                        0 <= age < WORKER_HEALTH_TTL_SECONDS
                        and value.get("queue") == settings.CELERY_AI_BATCH_QUEUE
                        and value.get("base_models")
                        and value.get("devices")
                    ):
                        workers.append(value)
                except (TypeError, ValueError, KeyError):
                    continue
    except Exception:
        # Readiness is fail-closed when Redis or a worker is unavailable.
        return []
    return workers
