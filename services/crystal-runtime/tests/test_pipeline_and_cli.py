"""End-to-end tests for acquisition, mock provider, pipeline, and CLI."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from crystal_runtime.acquisition import LocalImageSource
from crystal_runtime.cli import _build_metadata, build_parser
from crystal_runtime.cli import main as cli_main
from crystal_runtime.config import RuntimeConfig
from crystal_runtime.exceptions import ImageAcquisitionError
from crystal_runtime.pipeline import SequentialPipeline
from crystal_runtime.providers import MockInferenceProvider


def _write_synthetic_image(path: Path, width: int = 640, height: int = 480) -> Path:
    img = np.full((height, width, 3), 128, dtype=np.uint8)
    cv2.imwrite(str(path), img)
    return path


def test_local_image_source_missing_file(tmp_path: Path) -> None:
    source = LocalImageSource(tmp_path / "missing.png")
    with pytest.raises(ImageAcquisitionError, match="does not exist"):
        source.acquire()


def test_sequential_pipeline_with_mock_provider(tmp_path: Path) -> None:
    image_path = _write_synthetic_image(tmp_path / "sample.png")
    config = RuntimeConfig(provider="mock")
    provider = MockInferenceProvider(config.model_metadata)
    pipeline = SequentialPipeline(config=config, provider=provider)

    result = pipeline.run(LocalImageSource(image_path))

    assert result.provider == "mock"
    assert result.image_width == 640
    assert result.image_height == 480
    assert len(result.detections) == 2
    assert result.latency.total_ms >= 0.0


def test_cli_runs_on_synthetic_image(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    image_path = _write_synthetic_image(tmp_path / "cli_sample.png")

    exit_code = cli_main(["--image", str(image_path), "--provider", "mock"])

    assert exit_code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["provider"] == "mock"
    assert len(payload["detections"]) == 2


def test_cli_preserves_primary_task_signature_and_artifact_identity() -> None:
    signature = {
        "input_name": "image",
        "output_name": "scores",
        "input_shape": [1, 3, 224, 224],
        "output_shape": [1, 3],
        "num_classes": 3,
        "class_names": ["good", "scratch", "dent"],
        "output_kind": "probabilities",
    }
    args = build_parser().parse_args(
        [
            "--image",
            "image.png",
            "--provider",
            "onnx",
            "--task",
            "classification",
            "--signature",
            json.dumps(signature),
            "--model-checksum",
            "a" * 64,
            "--model-version-id",
            "version-1",
        ]
    )

    metadata = _build_metadata(args)

    assert metadata.task == "classification"
    assert metadata.signature == signature
    assert metadata.model_checksum == "a" * 64
    assert metadata.artifact_version_id == "version-1"
