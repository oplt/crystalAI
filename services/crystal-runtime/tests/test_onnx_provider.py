"""Targeted ONNX provider tests using a small fake session, not a downloaded model."""

import json
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
import pytest

from crystal_runtime.cli import main as cli_main
from crystal_runtime.config import ModelMetadata, RuntimeConfig, SupportedOutputFormat
from crystal_runtime.exceptions import InferenceError, UnsupportedModelFormatError
from crystal_runtime.providers.onnx import OnnxObjectDetectionProvider


class _FakeInput:
    name = "images"
    shape = [1, 3, 64, 64]
    type = "tensor(float)"


class _FakeOutput:
    name = "output0"
    shape = [1, 1, 6]


class _FakeSession:
    def __init__(self, model_path: str, sess_options, providers: list[str]) -> None:
        assert model_path.endswith("model.onnx")
        assert providers == ["CPUExecutionProvider"]
        self.closed = False

    def get_inputs(self) -> list[_FakeInput]:
        return [_FakeInput()]

    def get_outputs(self) -> list[_FakeOutput]:
        return [_FakeOutput()]

    def run(self, output_names: list[str], feed: dict[str, np.ndarray]) -> list[np.ndarray]:
        assert output_names == ["output0"]
        assert feed["images"].shape == (1, 3, 64, 64)
        return [np.array([[[8.0, 8.0, 56.0, 56.0, 0.9, 0.0]]], dtype=np.float32)]


def test_onnx_provider_loads_on_cpu_and_supports_predict_and_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ort, "InferenceSession", _FakeSession)
    model_path = tmp_path / "model.onnx"
    model_path.write_bytes(b"synthetic-test-model")
    metadata = ModelMetadata(
        input_name="images",
        input_width=64,
        input_height=64,
        output_format=SupportedOutputFormat.NMS_FREE,
    )
    provider = OnnxObjectDetectionProvider(
        model_path=model_path,
        metadata=metadata,
        config=RuntimeConfig(),
    )

    result = provider.predict(np.zeros((1, 3, 64, 64), dtype=np.float32))
    provider.close()

    assert result.raw_outputs["output0"].shape == (1, 1, 6)
    assert result.metadata["execution_provider"] == "CPUExecutionProvider"
    assert result.inference_time_ms >= 0.0
    assert provider._session is None


def test_onnx_provider_requires_a_model_file(tmp_path: Path) -> None:
    with pytest.raises(InferenceError, match="not found"):
        OnnxObjectDetectionProvider(model_path=tmp_path / "missing.onnx")


def test_onnx_provider_discovers_an_unspecified_input_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class NamedInput(_FakeInput):
        name = "input"

    class NamedSession(_FakeSession):
        def get_inputs(self) -> list[NamedInput]:
            return [NamedInput()]

    monkeypatch.setattr(ort, "InferenceSession", NamedSession)
    model_path = tmp_path / "model.onnx"
    model_path.write_bytes(b"synthetic-test-model")
    metadata = ModelMetadata(
        input_width=64,
        input_height=64,
        output_format=SupportedOutputFormat.NMS_FREE,
    )

    provider = OnnxObjectDetectionProvider(
        model_path=model_path, metadata=metadata, config=RuntimeConfig()
    )

    assert provider.metadata.input_name == "input"


def test_cli_adopts_static_model_dimensions_when_flags_are_omitted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(ort, "InferenceSession", _FakeSession)
    model_path = tmp_path / "model.onnx"
    model_path.write_bytes(b"synthetic-test-model")
    image_path = tmp_path / "image.png"
    cv2.imwrite(str(image_path), np.zeros((64, 64, 3), dtype=np.uint8))

    exit_code = cli_main(
        [
            "--image",
            str(image_path),
            "--provider",
            "onnx",
            "--model",
            str(model_path),
            "--output-format",
            "nms_free",
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["image_width"] == 64
    assert payload["image_height"] == 64


def test_onnx_provider_rejects_non_onnx_extension(tmp_path: Path) -> None:
    model_path = tmp_path / "model.txt"
    model_path.write_bytes(b"not-onnx")

    with pytest.raises(UnsupportedModelFormatError, match="extension"):
        OnnxObjectDetectionProvider(model_path=model_path)


def test_onnx_provider_rejects_unsupported_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class MultiInputSession(_FakeSession):
        def get_inputs(self) -> list[_FakeInput]:
            return [_FakeInput(), _FakeInput()]

    class DoubleInput(_FakeInput):
        type = "tensor(double)"

    class DoubleInputSession(_FakeSession):
        def get_inputs(self) -> list[DoubleInput]:
            return [DoubleInput()]

    cases = [
        (MultiInputSession, ModelMetadata(), "exactly 1"),
        (DoubleInputSession, ModelMetadata(), "input type"),
        (
            _FakeSession,
            ModelMetadata(input_name="other", input_width=64, input_height=64),
            "does not match",
        ),
        (
            _FakeSession,
            ModelMetadata(input_name="images", input_width=32, input_height=64),
            "input_width",
        ),
    ]
    model_path = tmp_path / "model.onnx"
    model_path.write_bytes(b"synthetic-test-model")

    for session_type, metadata, message in cases:
        monkeypatch.setattr(ort, "InferenceSession", session_type)
        with pytest.raises(UnsupportedModelFormatError, match=message):
            OnnxObjectDetectionProvider(model_path=model_path, metadata=metadata)
