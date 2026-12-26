"""GPU policy unit checks and opt-in, real-device release gates."""

import hashlib
import json
import os
import threading
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
import pytest

from crystal_runtime.config import RuntimeConfig
from crystal_runtime.exceptions import InferenceError
from crystal_runtime.inference.gpu_resources import GpuSessionLease
from crystal_runtime.inference.onnx import OnnxObjectDetectionProvider
from crystal_runtime.inference.onnx_session import CUDA_PROVIDER

FIXTURES = Path(__file__).parent / "fixtures" / "anomaly_segmentation_v1"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())


def _config(**overrides) -> RuntimeConfig:
    values = {
        "execution_profile": "gpu",
        "gpu_vram_budget_bytes": 1024,
        "gpu_model_vram_reservation_bytes": 512,
        "gpu_max_loaded_models": 2,
        "gpu_max_concurrent_inferences": 1,
        "gpu_admission_timeout_seconds": 0.1,
    }
    values.update(overrides)
    return RuntimeConfig(**values)


def test_gpu_profile_fails_closed_when_cuda_provider_is_unavailable(
    tmp_path: Path,
) -> None:
    if CUDA_PROVIDER in ort.get_available_providers():
        pytest.skip("CUDA provider exists; missing-provider check is covered by hardware gate")
    model_path = tmp_path / "model.onnx"
    model_path.write_bytes(b"not-loaded-without-cuda")

    with pytest.raises(InferenceError, match="does not provide CUDAExecutionProvider"):
        OnnxObjectDetectionProvider(model_path=model_path, config=_config())


def test_gpu_session_must_activate_cuda_and_failed_admission_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from crystal_runtime.inference import onnx_session

    class CpuOnlySession:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def get_providers(self) -> list[str]:
            return ["CPUExecutionProvider"]

    monkeypatch.setattr(onnx_session.ort, "get_available_providers", lambda: [CUDA_PROVIDER])
    monkeypatch.setattr(onnx_session.ort, "preload_dlls", lambda: None, raising=False)
    monkeypatch.setattr(onnx_session, "_cuda_device_memory", lambda _device_id: (1024, 2048))
    monkeypatch.setattr(onnx_session.ort, "InferenceSession", CpuOnlySession)
    path = tmp_path / "model.onnx"
    path.write_bytes(b"test")

    with pytest.raises(InferenceError, match="activated"):
        OnnxObjectDetectionProvider(model_path=path, config=_config())

    assert GpuSessionLease._devices == {}


def test_explicit_cpu_fallback_is_visible_in_session_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from crystal_runtime.inference import onnx_session

    class FallbackSession:
        def __init__(self, _path, *, providers, **_kwargs) -> None:
            assert providers == [
                (CUDA_PROVIDER, {"device_id": "0", "gpu_mem_limit": "512"}),
                "CPUExecutionProvider",
            ]

        def get_providers(self) -> list[str]:
            return [CUDA_PROVIDER, "CPUExecutionProvider"]

        def get_provider_options(self) -> dict:
            return {CUDA_PROVIDER: {"device_id": "0"}}

    monkeypatch.setattr(onnx_session.ort, "get_available_providers", lambda: [CUDA_PROVIDER])
    monkeypatch.setattr(onnx_session.ort, "preload_dlls", lambda: None, raising=False)
    monkeypatch.setattr(onnx_session, "_cuda_device_memory", lambda _device_id: (1024, 2048))
    monkeypatch.setattr(onnx_session.ort, "InferenceSession", FallbackSession)
    _session, metadata, lease = onnx_session.create_onnx_session(
        "unused.onnx",
        _config(gpu_cpu_fallback_policy="allow_cpu"),
        ort.SessionOptions(),
    )

    assert metadata["cpu_fallback_policy"] == "allow_cpu"
    assert metadata["active_execution_providers"] == [
        CUDA_PROVIDER,
        "CPUExecutionProvider",
    ]
    assert lease is not None
    lease.close()


def test_gpu_admission_bounds_model_loads_and_releases_reservations() -> None:
    config = _config(gpu_max_loaded_models=1)
    lease = GpuSessionLease.acquire(config)
    with pytest.raises(InferenceError, match="model admission limit"):
        GpuSessionLease.acquire(config)

    lease.close()
    replacement = GpuSessionLease.acquire(config)
    replacement.close()
    assert GpuSessionLease._devices == {}


def test_gpu_admission_rejects_reservations_over_observed_free_vram() -> None:
    config = _config()
    lease = GpuSessionLease.acquire(config, available_vram_bytes=700)
    with pytest.raises(InferenceError, match="VRAM admission denied"):
        GpuSessionLease.acquire(config, available_vram_bytes=700)

    lease.close()
    assert GpuSessionLease._devices == {}


def test_gpu_inference_concurrency_is_bounded_and_permit_is_released() -> None:
    lease = GpuSessionLease.acquire(_config())
    entered = threading.Event()
    completed = threading.Event()

    def infer() -> None:
        with lease.inference():
            entered.set()
            completed.wait(timeout=1)

    with lease.inference():
        worker = threading.Thread(target=infer)
        worker.start()
        assert not entered.wait(timeout=0.02)
    assert entered.wait(timeout=0.2)
    completed.set()
    worker.join(timeout=1)
    lease.close()
    assert not worker.is_alive()


real_gpu_test = pytest.mark.skipif(
    os.environ.get("CRYSTAL_RUNTIME_RUN_GPU_TESTS") != "1",
    reason="real NVIDIA validation is an explicit release gate",
)


def _stage_artifact(file_name: str):
    from crystal_runtime.providers.anomaly_segmentation import (
        AnomalyDetectionProvider,
        AnomalySignature,
        ArtifactReference,
        InstanceSegmentationProvider,
        SegmentationSignature,
    )

    entry = next(item for item in MANIFEST["fixtures"] if item["file"] == file_name)
    signature_type = AnomalySignature if entry["task"] == "anomaly" else SegmentationSignature
    provider_type = (
        AnomalyDetectionProvider if entry["task"] == "anomaly" else InstanceSegmentationProvider
    )
    return (
        provider_type,
        entry,
        ArtifactReference.model_validate(entry["artifact"]),
        signature_type.model_validate(entry["signature"]),
    )


def _image() -> np.ndarray:
    path = FIXTURES / MANIFEST["input"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == MANIFEST["input_sha256"]
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert image is not None
    return image


@pytest.mark.gpu
@real_gpu_test
def test_real_cuda_parity_mixed_models_restart_and_provider_metadata() -> None:
    image = _image()
    config = _config(
        gpu_vram_budget_bytes=1024 * 1024 * 1024,
        gpu_model_vram_reservation_bytes=256 * 1024 * 1024,
    )
    anomaly_type, anomaly_entry, anomaly_ref, anomaly_signature = _stage_artifact("anomaly.onnx")
    segmentation_type, segmentation_entry, segmentation_ref, segmentation_signature = (
        _stage_artifact("segmentation_nchw.onnx")
    )
    anomaly_path = FIXTURES / anomaly_entry["file"]
    segmentation_path = FIXTURES / segmentation_entry["file"]

    cpu_anomaly = anomaly_type(
        model_path=anomaly_path,
        artifact=anomaly_ref,
        signature=anomaly_signature,
        allow_test_artifacts=True,
        config=RuntimeConfig(execution_profile="cpu"),
    )
    cpu_segmentation = segmentation_type(
        model_path=segmentation_path,
        artifact=segmentation_ref,
        signature=segmentation_signature,
        allow_test_artifacts=True,
        config=RuntimeConfig(execution_profile="cpu"),
    )
    gpu_anomaly = anomaly_type(
        model_path=anomaly_path,
        artifact=anomaly_ref,
        signature=anomaly_signature,
        allow_test_artifacts=True,
        config=config,
    )
    gpu_segmentation = segmentation_type(
        model_path=segmentation_path,
        artifact=segmentation_ref,
        signature=segmentation_signature,
        allow_test_artifacts=True,
        config=config,
    )
    try:
        cpu_result = cpu_anomaly.predict(image)
        cpu_segmentation_result = cpu_segmentation.predict(image)
        gpu_result = gpu_anomaly.predict(image)
        segmentation_result = gpu_segmentation.predict(image)
        assert gpu_result.score == pytest.approx(cpu_result.score, abs=1e-5)
        assert segmentation_result.area_px == pytest.approx(
            segmentation_entry["expected"]["area_px"]
        )
        assert np.asarray(segmentation_result.heatmap) == pytest.approx(
            np.asarray(cpu_segmentation_result.heatmap), abs=1e-5
        )
        assert gpu_result.runtime["execution_provider"] == CUDA_PROVIDER
        assert gpu_result.runtime["device"].startswith("cuda:")
        assert gpu_result.runtime["onnxruntime_version"] == ort.__version__
        assert gpu_result.runtime["cuda_runtime_version"]
        assert gpu_result.runtime["cudnn_version"]
        assert gpu_result.runtime["free_vram_bytes_at_load"] > 0
        assert (
            gpu_result.runtime["total_vram_bytes"] >= gpu_result.runtime["free_vram_bytes_at_load"]
        )
        assert gpu_result.inference_time_ms >= 0
    finally:
        cpu_anomaly.close()
        cpu_segmentation.close()
        gpu_anomaly.close()
        gpu_segmentation.close()

    restarted = anomaly_type(
        model_path=anomaly_path,
        artifact=anomaly_ref,
        signature=anomaly_signature,
        allow_test_artifacts=True,
        config=config,
    )
    try:
        assert restarted.predict(image).runtime["execution_provider"] == CUDA_PROVIDER
    finally:
        restarted.close()


@pytest.mark.gpu
@real_gpu_test
def test_real_cuda_reports_out_of_memory_without_cpu_retry() -> None:
    anomaly_type, entry, reference, signature = _stage_artifact("anomaly.onnx")
    with pytest.raises(InferenceError):
        provider = anomaly_type(
            model_path=FIXTURES / entry["file"],
            artifact=reference,
            signature=signature,
            allow_test_artifacts=True,
            config=RuntimeConfig(
                execution_profile="gpu",
                gpu_vram_budget_bytes=1,
                gpu_model_vram_reservation_bytes=1,
                gpu_cpu_fallback_policy="disabled",
            ),
        )
        try:
            provider.predict(_image())
        finally:
            provider.close()
