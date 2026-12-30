"""Real ONNX anomaly/segmentation gold fixtures and fail-closed tests."""

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from crystal_runtime.exceptions import CrystalRuntimeError

FIXTURES = Path(__file__).parent / "fixtures" / "anomaly_segmentation_v1"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())


def _entry(file_name: str) -> dict:
    return next(item for item in MANIFEST["fixtures"] if item["file"] == file_name)


def _image() -> np.ndarray:
    path = FIXTURES / MANIFEST["input"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == MANIFEST["input_sha256"]
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert image is not None
    return image


def _artifact(entry: dict):
    from crystal_runtime.providers.anomaly_segmentation import ArtifactReference

    return ArtifactReference.model_validate(entry["artifact"])


def _signature(entry: dict):
    from crystal_runtime.providers.anomaly_segmentation import (
        AnomalySignature,
        SegmentationSignature,
    )

    signature_type = AnomalySignature if entry["task"] == "anomaly" else SegmentationSignature
    return signature_type.model_validate(entry["signature"])


def _provider(entry: dict, *, allow_test_artifacts: bool = True):
    from crystal_runtime.providers.anomaly_segmentation import (
        AnomalyDetectionProvider,
        InstanceSegmentationProvider,
    )

    provider_type = (
        AnomalyDetectionProvider if entry["task"] == "anomaly" else InstanceSegmentationProvider
    )
    return provider_type(
        model_path=FIXTURES / entry["file"],
        artifact=_artifact(entry),
        signature=_signature(entry),
        allow_test_artifacts=allow_test_artifacts,
    )


def test_real_anomaly_graph_returns_score_and_model_lineage() -> None:
    entry = _entry("anomaly.onnx")
    result = _provider(entry).predict(_image())
    assert result.score == pytest.approx(entry["expected"]["score"], abs=1e-6)
    assert result.model_version_id == entry["artifact"]["model_version_id"]
    assert result.model_version == entry["artifact"]["model_version"]
    assert result.model_checksum == entry["artifact"]["checksum"]
    assert result.preprocessing["resize_strategy"] == "stretch"


@pytest.mark.parametrize("file_name", ["segmentation_nchw.onnx", "segmentation_nhwc.onnx"])
def test_real_segmentation_graphs_restore_declared_mask_layout(file_name: str) -> None:
    entry = _entry(file_name)
    result = _provider(entry).predict(_image())
    assert result.area_px == pytest.approx(entry["expected"]["area_px"])
    assert np.asarray(result.mask) == pytest.approx(np.asarray(entry["expected"]["mask"]))
    assert np.asarray(result.heatmap).shape == (8, 8)
    assert result.model_checksum == entry["artifact"]["checksum"]


def test_empty_segmentation_mask_is_valid_and_produces_no_detection() -> None:
    entry = _entry("segmentation_empty.onnx")
    image = _image()
    result = _provider(entry).predict(image)
    assert result.area_px == 0.0
    assert result.mask == entry["expected"]["mask"]
    assert result.to_detections(image) == []


def test_classification_primary_dispatch_runs_a_real_signed_onnx_session() -> None:
    from crystal_runtime.config import RuntimeConfig
    from crystal_runtime.providers.anomaly_segmentation import create_primary_task_provider

    entry = _entry("anomaly.onnx")
    signature = {
        **{
            key: entry["signature"][key]
            for key in (
                "input_name",
                "output_name",
                "input_shape",
                "output_shape",
                "mean",
                "std",
                "preprocessing",
            )
            if key in entry["signature"]
        },
        "num_classes": 1,
        "class_names": ["good"],
    }
    provider = create_primary_task_provider(
        task="classification",
        model_path=FIXTURES / entry["file"],
        checksum=entry["artifact"]["checksum"],
        model_version_id=entry["artifact"]["model_version_id"],
        model_version=entry["artifact"]["model_version"],
        signature=signature,
        config=RuntimeConfig(execution_profile="cpu"),
    )
    try:
        detections, rule_detections, inference_ms, _runtime = provider.predict_image(_image())
    finally:
        provider.close()

    assert len(detections) == len(rule_detections) == 1
    assert detections[0].class_name == "good"
    assert detections[0].confidence == pytest.approx(1.0)
    assert inference_ms >= 0


def test_test_only_artifacts_require_explicit_opt_in_and_checksum() -> None:
    entry = _entry("anomaly.onnx")
    with pytest.raises(CrystalRuntimeError):
        _provider(entry, allow_test_artifacts=False)

    artifact = _artifact(entry).model_copy(update={"checksum": "0" * 64})
    from crystal_runtime.providers.anomaly_segmentation import AnomalyDetectionProvider

    with pytest.raises(CrystalRuntimeError):
        AnomalyDetectionProvider(
            model_path=FIXTURES / entry["file"],
            artifact=artifact,
            signature=_signature(entry),
            allow_test_artifacts=True,
        )

    unapproved = _artifact(entry).model_copy(update={"status": "test_only"})
    with pytest.raises(CrystalRuntimeError):
        AnomalyDetectionProvider(
            model_path=FIXTURES / entry["file"],
            artifact=unapproved,
            signature=_signature(entry),
            allow_test_artifacts=True,
        )


def test_corrupt_and_unsupported_artifacts_are_errors() -> None:
    entry = _entry("anomaly.onnx")
    from crystal_runtime.providers.anomaly_segmentation import (
        AnomalyDetectionProvider,
        InstanceSegmentationProvider,
    )

    corrupt_path = FIXTURES / MANIFEST["invalid"]["corrupt"]
    corrupt_artifact = _artifact(entry).model_copy(
        update={"checksum": MANIFEST["invalid"]["corrupt_sha256"]}
    )
    with pytest.raises(CrystalRuntimeError):
        AnomalyDetectionProvider(
            model_path=corrupt_path,
            artifact=corrupt_artifact,
            signature=_signature(entry),
            allow_test_artifacts=True,
        )
    with pytest.raises(CrystalRuntimeError):
        InstanceSegmentationProvider(
            model_path=FIXTURES / entry["file"],
            artifact=_artifact(entry),
            signature=_signature(_entry("segmentation_nchw.onnx")),
            allow_test_artifacts=True,
        )


def test_out_of_range_anomaly_output_is_an_error() -> None:
    entry = _entry("anomaly.onnx")
    invalid_path = FIXTURES / MANIFEST["invalid"]["out_of_bounds"]
    artifact = _artifact(entry).model_copy(
        update={"checksum": hashlib.sha256(invalid_path.read_bytes()).hexdigest()}
    )
    from crystal_runtime.providers.anomaly_segmentation import AnomalyDetectionProvider

    provider = AnomalyDetectionProvider(
        model_path=invalid_path,
        artifact=artifact,
        signature=_signature(entry),
        allow_test_artifacts=True,
    )
    with pytest.raises(CrystalRuntimeError):
        provider.predict(_image())


def test_unsupported_image_shape_is_an_error() -> None:
    entry = _entry("anomaly.onnx")
    with pytest.raises(CrystalRuntimeError):
        _provider(entry).predict(np.zeros((4, 4), dtype=np.uint8))


def test_segmentation_mask_is_restored_to_original_image_coordinates() -> None:
    entry = _entry("segmentation_nchw.onnx")
    image = cv2.resize(_image(), (16, 16), interpolation=cv2.INTER_NEAREST)
    result = _provider(entry).predict(image)
    assert np.asarray(result.mask).shape == (16, 16)
    assert np.asarray(result.heatmap).shape == (16, 16)
    assert result.area_px == pytest.approx(128.0)


def test_out_of_range_segmentation_probability_is_an_error() -> None:
    entry = _entry("segmentation_nchw.onnx")
    image = _image()
    # cv2 reads BGR; this makes the first normalized RGB value 60/255.
    image[0, 0] = [10, 20, 60]
    with pytest.raises(CrystalRuntimeError):
        _provider(entry).predict(image)


def test_advanced_export_uses_real_onnx_adapters() -> None:
    from crystal_runtime.providers.advanced import AnomalyDetectionProvider as exported_anomaly
    from crystal_runtime.providers.advanced import (
        InstanceSegmentationProvider as exported_segmentation,
    )
    from crystal_runtime.providers.anomaly_segmentation import (
        AnomalyDetectionProvider as real_anomaly,
    )
    from crystal_runtime.providers.anomaly_segmentation import (
        InstanceSegmentationProvider as real_segmentation,
    )

    assert exported_anomaly is real_anomaly
    assert exported_segmentation is real_segmentation


def test_onnx_runtime_failure_publishes_error_not_pass(monkeypatch) -> None:
    from unittest.mock import Mock

    from crystal_runtime.config import RuntimeConfig
    from crystal_runtime.contracts import ImageFrame
    from crystal_runtime.exceptions import InferenceError
    from crystal_runtime.pipeline.continuous import ContinuousPipeline

    entry = _entry("anomaly.onnx")
    provider = _provider(entry)

    def fail(_image):
        raise InferenceError("synthetic runtime failure")

    monkeypatch.setattr(provider, "_run", fail)
    publisher = Mock()
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(), provider=provider, source=Mock(), event_publisher=publisher
    )
    image = _image()
    frame = ImageFrame(
        source="gold",
        image=image,
        width=image.shape[1],
        height=image.shape[0],
        channels=image.shape[2],
    )
    try:
        with pytest.raises(CrystalRuntimeError):
            pipeline.trigger(frame, timeout=0.5)
        evaluation = publisher.publish_result.call_args.kwargs["rule_evaluation"]
        assert evaluation["decision"] == "ERROR"
    finally:
        pipeline.close()
