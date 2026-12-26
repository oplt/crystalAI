"""Real ONNX execution against versioned test-only graphs and fixed references."""

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import ImageFrame
from crystal_runtime.inference.onnx import OnnxObjectDetectionProvider
from crystal_runtime.pipeline.executor import SequentialPipeline
from crystal_runtime.preprocessing.opencv import preprocess_image

ROOT = Path(__file__).resolve().parents[3] / "tests/fixtures/crystal/onnx_v1"
MANIFEST = json.loads((ROOT / "manifest.json").read_text())


@pytest.mark.parametrize("fixture", MANIFEST["fixtures"], ids=lambda item: item["file"])
def test_reference_detections_using_real_onnx_runtime(fixture):
    path = ROOT / fixture["file"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == fixture["sha256"]
    assert (
        hashlib.sha256((ROOT / MANIFEST["input"]).read_bytes()).hexdigest()
        == MANIFEST["input_sha256"]
    )
    metadata = ModelMetadata(
        model_id="fixture-only", model_version="fixture-v1", **fixture["metadata"]
    )
    provider = OnnxObjectDetectionProvider(path, metadata=metadata)
    try:
        config = RuntimeConfig(provider="onnx", model_metadata=metadata)
        result = SequentialPipeline(config, provider).run(ROOT / MANIFEST["input"])
    finally:
        provider.close()
    assert result.model_version == "fixture-v1"
    assert len(result.detections) == len(fixture["detections"])
    for actual, expected in zip(result.detections, fixture["detections"], strict=True):
        assert actual.class_id == expected["class_id"]
        assert actual.confidence == pytest.approx(expected["confidence"], abs=1e-6)
        assert actual.bbox.model_dump() == pytest.approx(expected["bbox"], abs=1e-6)


def test_rgb_channel_order_normalization_and_padding():
    image = cv2.imread(str(ROOT / MANIFEST["input"]))
    frame = ImageFrame(source="fixture", image=image, width=8, height=4, channels=3)
    tensor = preprocess_image(frame, ModelMetadata(input_width=8, input_height=8)).tensor
    assert tensor.dtype == np.float32 and tensor.flags.c_contiguous
    assert tensor.shape == (1, 3, 8, 8)
    assert tensor[0, :, 3, 3] == pytest.approx(np.array([30, 20, 10]) / 255)
    assert tensor[0, :, 0, 0] == pytest.approx(np.array([114, 114, 114]) / 255)


def test_nonfinite_pixels_are_invalid_images():
    from crystal_runtime.exceptions import ImageValidationError

    frame = ImageFrame(
        source="invalid", image=np.full((4, 8, 3), np.nan), width=8, height=4, channels=3
    )
    with pytest.raises(ImageValidationError, match="non-finite"):
        preprocess_image(frame, ModelMetadata(input_width=8, input_height=8))
