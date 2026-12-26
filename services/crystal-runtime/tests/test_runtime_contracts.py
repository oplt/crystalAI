"""Contract tests for the standalone runtime APIs and CLI output."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from pydantic import ValidationError

from crystal_runtime.cli import main as cli_main
from crystal_runtime.config import ModelMetadata, RuntimeConfig, SupportedOutputFormat
from crystal_runtime.contracts import BoundingBox, Detection, ImageFrame
from crystal_runtime.pipeline import SequentialPipeline
from crystal_runtime.providers import MockInferenceProvider


def test_detection_contract_serializes_standard_class_name_and_xyxy_list() -> None:
    detection = Detection(
        class_id=0,
        class_name="scratch",
        confidence=0.94,
        bbox=BoundingBox(x1=120, y1=80, x2=340, y2=210),
    )

    payload = detection.model_dump(mode="json")

    assert payload["class_name"] == "scratch"
    assert detection.label == "scratch"
    assert payload["bbox"] == [120.0, 80.0, 340.0, 210.0]


def test_detection_rejects_conflicting_label_and_class_name() -> None:
    with pytest.raises(ValueError, match="conflicting"):
        Detection(
            class_id=0,
            label="scratch",
            class_name="dent",
            confidence=0.94,
            bbox=BoundingBox(x1=120, y1=80, x2=340, y2=210),
        )


def test_configuration_rejects_invalid_provider_and_zero_std() -> None:
    with pytest.raises(ValidationError):
        RuntimeConfig(provider="not-a-provider")
    with pytest.raises(ValidationError):
        ModelMetadata(std=(0.0, 255.0, 255.0))
    with pytest.raises(ValidationError, match="requires execution_profile"):
        RuntimeConfig(gpu_cpu_fallback_policy="allow_cpu")
    with pytest.raises(ValidationError, match="cannot exceed"):
        RuntimeConfig(
            execution_profile="gpu",
            gpu_vram_budget_bytes=1024,
            gpu_model_vram_reservation_bytes=2048,
        )


def test_mock_provider_supports_load_predict_and_close() -> None:
    provider = MockInferenceProvider(ModelMetadata(input_width=64, input_height=64))
    image = np.zeros((1, 3, 64, 64), dtype=np.float32)

    provider.load("unused-model")
    first = provider.predict(image)
    second = provider.predict(image)
    provider.close()

    assert np.array_equal(first.raw_outputs["output0"], second.raw_outputs["output0"])
    assert first.inference_time_ms >= 0.0


def test_pipeline_accepts_predict_only_inference_provider() -> None:
    class PredictOnlyProvider:
        name = "predict-only"

        def __init__(self) -> None:
            self.seen_shape: tuple[int, ...] | None = None

        def load(self, model_path: str) -> None:
            return None

        def predict(self, image: np.ndarray):
            self.seen_shape = image.shape
            return {
                "raw_outputs": {
                    "output0": np.array([[[8.0, 8.0, 56.0, 56.0, 0.9, 0.0]]], dtype=np.float32)
                },
                "provider_name": self.name,
                "model_id": "predict-only-model",
            }

        def close(self) -> None:
            return None

    class MemorySource:
        def acquire(self) -> ImageFrame:
            return ImageFrame(
                source="memory",
                image=np.zeros((64, 64, 3), dtype=np.uint8),
                width=64,
                height=64,
                channels=3,
            )

    provider = PredictOnlyProvider()
    config = RuntimeConfig(
        model_metadata=ModelMetadata(
            input_width=64,
            input_height=64,
            output_format=SupportedOutputFormat.NMS_FREE,
        )
    )

    result = SequentialPipeline(config=config, provider=provider).run(MemorySource())

    assert provider.seen_shape == (1, 3, 64, 64)
    assert len(result.detections) == 1


def test_cli_emits_standardized_result_fields(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    image_path = tmp_path / "contract.png"
    cv2.imwrite(str(image_path), np.full((64, 64, 3), 128, dtype=np.uint8))

    exit_code = cli_main(["--image", str(image_path), "--provider", "mock"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["model_version"] == "demo-v1"
    assert payload["inference_time_ms"] >= 0.0
    assert payload["detections"][0]["class_name"]
    assert isinstance(payload["detections"][0]["bbox"], list)
    assert len(payload["detections"][0]["bbox"]) == 4


def test_step2_package_import_paths_are_available() -> None:
    from crystal_runtime.acquisition.base import ImageSource
    from crystal_runtime.acquisition.image import LocalImageSource
    from crystal_runtime.inference.base import InferenceProvider
    from crystal_runtime.inference.mock import MockInferenceProvider as CanonicalMock
    from crystal_runtime.inference.onnx import OnnxObjectDetectionProvider
    from crystal_runtime.pipeline.executor import SequentialPipeline as CanonicalPipeline
    from crystal_runtime.postprocessing.detection import postprocess_detections
    from crystal_runtime.preprocessing.base import Preprocessor
    from crystal_runtime.preprocessing.opencv import OpenCVPreprocessor

    assert ImageSource is not None
    assert LocalImageSource is not None
    assert InferenceProvider is not None
    assert CanonicalMock is not None
    assert OnnxObjectDetectionProvider is not None
    assert CanonicalPipeline is not None
    assert postprocess_detections is not None
    assert Preprocessor is not None
    assert OpenCVPreprocessor is not None
