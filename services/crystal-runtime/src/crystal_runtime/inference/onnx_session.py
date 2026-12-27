"""Shared strict ONNX session setup for CPU and optional CUDA profiles."""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
from importlib.resources import files
from typing import Any

import onnxruntime as ort

from crystal_runtime.config import RuntimeConfig
from crystal_runtime.exceptions import InferenceError, ProviderUnavailableError
from crystal_runtime.inference.gpu_resources import GpuSessionLease

logger = logging.getLogger(__name__)
CUDA_PROVIDER = "CUDAExecutionProvider"
CPU_PROVIDER = "CPUExecutionProvider"


def _cuda_runtime_versions() -> dict[str, str | None]:
    versions: dict[str, str | None] = {"cuda_runtime_version": None, "cudnn_version": None}
    try:
        library_path = ctypes.util.find_library("cudart")
        if library_path is None:
            library_path = _packaged_library("nvidia.cuda_runtime", "libcudart")
        if library_path:
            runtime = ctypes.CDLL(library_path)
            version = ctypes.c_int()
            if runtime.cudaRuntimeGetVersion(ctypes.byref(version)) == 0:
                major, remainder = divmod(version.value, 1000)
                versions["cuda_runtime_version"] = f"{major}.{remainder // 10}"
    except (AttributeError, OSError):
        pass
    try:
        library_path = ctypes.util.find_library("cudnn")
        if library_path is None:
            library_path = _packaged_library("nvidia.cudnn", "libcudnn")
        if library_path:
            version = int(ctypes.CDLL(library_path).cudnnGetVersion())
            major, remainder = divmod(version, 10000)
            minor, patch = divmod(remainder, 100)
            versions["cudnn_version"] = f"{major}.{minor}.{patch}"
    except (AttributeError, OSError):
        pass
    return versions


def _packaged_library(package: str, prefix: str) -> str | None:
    try:
        package_root = files(package)
        for directory in ("lib", "lib64", "bin"):
            library_dir = package_root.joinpath(directory)
            for path in library_dir.iterdir():
                if path.name.startswith(prefix) and path.is_file():
                    return str(path)
    except (ModuleNotFoundError, OSError, TypeError):
        return None
    return None


def _cuda_device_memory(device_id: int) -> tuple[int, int]:
    library_path = ctypes.util.find_library("cudart") or _packaged_library(
        "nvidia.cuda_runtime", "libcudart"
    )
    if library_path is None:
        raise ProviderUnavailableError(
            "Could not locate CUDA runtime libraries for GPU memory admission."
        )
    runtime = ctypes.CDLL(library_path)
    runtime.cudaSetDevice.argtypes = [ctypes.c_int]
    runtime.cudaSetDevice.restype = ctypes.c_int
    status = runtime.cudaSetDevice(device_id)
    if status != 0:
        raise ProviderUnavailableError(
            f"Could not select CUDA device {device_id} (CUDA status {status})."
        )
    free_bytes = ctypes.c_size_t()
    total_bytes = ctypes.c_size_t()
    runtime.cudaMemGetInfo.argtypes = [
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.POINTER(ctypes.c_size_t),
    ]
    runtime.cudaMemGetInfo.restype = ctypes.c_int
    status = runtime.cudaMemGetInfo(ctypes.byref(free_bytes), ctypes.byref(total_bytes))
    if status != 0:
        raise InferenceError(
            f"Could not inspect CUDA device {device_id} memory (CUDA status {status})."
        )
    return free_bytes.value, total_bytes.value


def create_onnx_session(
    model_path: str,
    config: RuntimeConfig,
    session_options: Any,
) -> tuple[Any, dict[str, Any], GpuSessionLease | None]:
    """Load a session, prove its requested provider is active, and reserve GPU resources."""
    if config.execution_profile == "cpu":
        try:
            session = ort.InferenceSession(
                model_path,
                sess_options=session_options,
                providers=[CPU_PROVIDER],
            )
        except Exception as exc:
            raise InferenceError(f"Failed to load ONNX model '{model_path}': {exc}") from exc
        return (
            session,
            {
                "execution_profile": "cpu",
                "execution_provider": CPU_PROVIDER,
                "active_execution_providers": session.get_providers(),
                "onnxruntime_version": ort.__version__,
                "device": "cpu",
            },
            None,
        )

    available = ort.get_available_providers()
    if CUDA_PROVIDER not in available:
        raise ProviderUnavailableError(
            "GPU execution was requested, but this ONNX Runtime installation does not "
            f"provide {CUDA_PROVIDER}; available providers: {available}."
        )

    preload_dlls = getattr(ort, "preload_dlls", None)
    if not callable(preload_dlls):
        raise ProviderUnavailableError(
            "GPU execution requires ONNX Runtime's CUDA/cuDNN library loader."
        )
    try:
        preload_dlls()
    except Exception as exc:
        raise ProviderUnavailableError(
            f"Could not load the CUDA/cuDNN runtime libraries: {exc}"
        ) from exc

    free_vram_bytes, total_vram_bytes = _cuda_device_memory(config.gpu_device_id)
    if free_vram_bytes < config.gpu_model_vram_reservation_bytes:
        raise InferenceError(
            f"GPU device {config.gpu_device_id} has {free_vram_bytes} free bytes, below the "
            f"per-model reservation of {config.gpu_model_vram_reservation_bytes} bytes."
        )
    lease = GpuSessionLease.acquire(config, available_vram_bytes=free_vram_bytes)
    cuda_options = {
        "device_id": str(config.gpu_device_id),
        "gpu_mem_limit": str(config.gpu_model_vram_reservation_bytes),
    }
    providers: list[Any] = [(CUDA_PROVIDER, cuda_options)]
    if config.gpu_cpu_fallback_policy == "allow_cpu":
        providers.append(CPU_PROVIDER)
    else:
        session_options.add_session_config_entry("session.disable_cpu_ep_fallback", "1")

    try:
        session = ort.InferenceSession(
            model_path,
            sess_options=session_options,
            providers=providers,
        )
        active_providers = session.get_providers()
        if not active_providers or active_providers[0] != CUDA_PROVIDER:
            raise InferenceError(
                f"GPU execution was requested, but the session activated "
                f"{active_providers or 'no execution providers'}."
            )
        if config.gpu_cpu_fallback_policy == "disabled" and CPU_PROVIDER in active_providers:
            raise InferenceError(
                "GPU-only execution was requested, but the session also activated "
                "CPUExecutionProvider."
            )
        disable_fallback = getattr(session, "disable_fallback", None)
        if callable(disable_fallback):
            disable_fallback()
        provider_options = session.get_provider_options().get(CUDA_PROVIDER, {})
    except Exception as exc:
        lease.close()
        if isinstance(exc, InferenceError):
            raise
        raise InferenceError(
            f"Failed to initialize CUDA ONNX model '{model_path}' on device "
            f"{config.gpu_device_id}: {exc}"
        ) from exc

    if config.gpu_cpu_fallback_policy == "allow_cpu":
        logger.warning(
            "ONNX CUDA session permits explicit CPU fallback",
            extra={"device_id": config.gpu_device_id},
        )
    metadata: dict[str, Any] = {
        "execution_profile": "gpu",
        "execution_provider": CUDA_PROVIDER,
        "active_execution_providers": active_providers,
        "provider_options": provider_options,
        "cpu_fallback_policy": config.gpu_cpu_fallback_policy,
        "onnxruntime_version": ort.__version__,
        "cuda_execution_provider_version": ort.__version__,
        "device": f"cuda:{config.gpu_device_id}",
        "device_id": config.gpu_device_id,
        "free_vram_bytes_at_load": free_vram_bytes,
        "total_vram_bytes": total_vram_bytes,
        **_cuda_runtime_versions(),
    }
    return session, metadata, lease


__all__ = ["create_onnx_session"]
