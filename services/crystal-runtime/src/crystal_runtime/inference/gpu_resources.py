"""Process-wide GPU memory admission and bounded per-device inference concurrency."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from crystal_runtime.config import RuntimeConfig
from crystal_runtime.exceptions import InferenceError


@dataclass
class _DevicePool:
    budget_bytes: int
    configured_budget_bytes: int
    reservation_bytes: int
    max_loaded_models: int
    max_concurrent_inferences: int
    admission_timeout_seconds: float
    loaded_models: int = 0
    reserved_bytes: int = 0
    inference_slots: threading.BoundedSemaphore | None = None

    def __post_init__(self) -> None:
        self.inference_slots = threading.BoundedSemaphore(self.max_concurrent_inferences)


class GpuSessionLease:
    """One loaded model's process-wide VRAM reservation and inference permit pool."""

    _lock = threading.Lock()
    _devices: dict[int, _DevicePool] = {}

    def __init__(self, device_id: int, pool: _DevicePool) -> None:
        self._device_id = device_id
        self._pool = pool
        self._closed = False

    @classmethod
    def acquire(
        cls,
        config: RuntimeConfig,
        *,
        available_vram_bytes: int | None = None,
    ) -> GpuSessionLease:
        device_id = config.gpu_device_id
        reservation = config.gpu_model_vram_reservation_bytes
        policy = (
            config.gpu_vram_budget_bytes,
            reservation,
            config.gpu_max_loaded_models,
            config.gpu_max_concurrent_inferences,
            config.gpu_admission_timeout_seconds,
        )
        with cls._lock:
            pool = cls._devices.get(device_id)
            if pool is None:
                effective_budget = min(
                    config.gpu_vram_budget_bytes,
                    available_vram_bytes
                    if available_vram_bytes is not None
                    else config.gpu_vram_budget_bytes,
                )
                pool = _DevicePool(effective_budget, *policy)
                cls._devices[device_id] = pool
            elif (
                pool.configured_budget_bytes,
                pool.reservation_bytes,
                pool.max_loaded_models,
                pool.max_concurrent_inferences,
                pool.admission_timeout_seconds,
            ) != policy:
                if pool.loaded_models:
                    raise InferenceError(
                        f"GPU device {device_id} already has sessions with a different "
                        "resource policy."
                    )
                effective_budget = min(
                    config.gpu_vram_budget_bytes,
                    available_vram_bytes
                    if available_vram_bytes is not None
                    else config.gpu_vram_budget_bytes,
                )
                pool = _DevicePool(effective_budget, *policy)
                cls._devices[device_id] = pool

            if pool.loaded_models >= pool.max_loaded_models:
                raise InferenceError(f"GPU device {device_id} model admission limit reached.")
            if pool.reserved_bytes + reservation > pool.budget_bytes:
                raise InferenceError(
                    f"GPU device {device_id} VRAM admission denied: requested "
                    f"{reservation} bytes with {pool.reserved_bytes} of "
                    f"{pool.budget_bytes} bytes already reserved."
                )
            pool.loaded_models += 1
            pool.reserved_bytes += reservation
        return cls(device_id, pool)

    @contextmanager
    def inference(self) -> Iterator[None]:
        slots = self._pool.inference_slots
        if slots is None or not slots.acquire(timeout=self._pool.admission_timeout_seconds):
            raise InferenceError(f"GPU device {self._device_id} inference admission timed out.")
        try:
            yield
        finally:
            slots.release()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._pool.loaded_models -= 1
            self._pool.reserved_bytes -= self._pool.reservation_bytes
            if self._pool.loaded_models == 0:
                self._devices.pop(self._device_id, None)
            self._closed = True


__all__ = ["GpuSessionLease"]
