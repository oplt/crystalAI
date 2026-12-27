"""Real Tesseract OCR gold and failure-contract tests."""

import hashlib
import json
import subprocess
from pathlib import Path

import cv2
import pytest

from crystal_runtime.exceptions import CrystalRuntimeError
from crystal_runtime.rules.advanced import TextValidationRule
from crystal_runtime.rules.base import InspectionRuleConfig

FIXTURES = Path(__file__).parent / "fixtures" / "ocr_v1"


def _image(name: str):
    reference = json.loads((FIXTURES / "reference.json").read_text())
    path = FIXTURES / name
    assert hashlib.sha256(path.read_bytes()).hexdigest() == reference["images"][name]["sha256"]
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if name != "corrupt.png":
        assert image is not None
    return image, reference


def test_real_tesseract_gold_image_returns_text_confidence_and_engine_lineage() -> None:
    from crystal_runtime.providers.ocr import OCRProvider

    image, reference = _image("gold.png")
    result = OCRProvider().predict(image)
    expected = reference["images"]["gold.png"]
    assert result.text == expected["expected_text"]
    assert result.confidence >= expected["minimum_confidence"]
    assert result.accepted is True
    assert result.engine == "tesseract"
    assert result.engine_version.startswith("tesseract")
    assert result.language == "eng"
    assert result.words and all(0.0 <= word.confidence <= 1.0 for word in result.words)


def test_blank_gold_image_is_empty_and_unaccepted() -> None:
    from crystal_runtime.providers.ocr import OCRProvider

    image, _ = _image("blank.png")
    result = OCRProvider().predict(image)
    assert result.text == ""
    assert result.confidence == 0.0
    assert result.accepted is False
    outcome = TextValidationRule(
        InspectionRuleConfig(rule_type="text_validation", expected_text="SN-123")
    ).evaluate([result.to_detection(image)])
    assert outcome.passed is False


def test_low_confidence_ocr_cannot_pass_text_validation() -> None:
    from crystal_runtime.providers.ocr import OCRProvider, OCRSettings

    image, _ = _image("gold.png")
    result = OCRProvider(OCRSettings(confidence_threshold=0.95)).predict(image)
    assert result.accepted is False
    detection = result.to_detection(image)
    assert detection.text is None
    assert detection.text_confidence == result.confidence
    outcome = TextValidationRule(
        InspectionRuleConfig(
            rule_type="text_validation",
            expected_text="SN-123",
            min_confidence=0.95,
        )
    ).evaluate([detection])
    assert outcome.passed is False


def test_corrupt_image_is_an_ocr_error() -> None:
    from crystal_runtime.providers.ocr import OCRProvider

    image, _ = _image("corrupt.png")
    with pytest.raises(CrystalRuntimeError):
        OCRProvider().predict(image)


def test_timeout_is_bounded_and_never_becomes_text(monkeypatch) -> None:
    from crystal_runtime.providers.ocr import OCRProvider

    image, _ = _image("gold.png")

    def fake_run(command, **kwargs):
        assert isinstance(command, list)
        assert kwargs.get("shell") is False
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, stdout="tesseract 5.5.0\n", stderr="")
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(CrystalRuntimeError):
        OCRProvider().predict(image)


def test_engine_failure_and_malformed_tsv_are_errors(monkeypatch) -> None:
    from crystal_runtime.providers.ocr import OCRProvider

    image, _ = _image("gold.png")

    def engine_failure(command, **_kwargs):
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, stdout="tesseract 5.5.0\n", stderr="")
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="engine failed")

    monkeypatch.setattr(subprocess, "run", engine_failure)
    with pytest.raises(CrystalRuntimeError):
        OCRProvider().predict(image)

    def malformed_output(command, **_kwargs):
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, stdout="tesseract 5.5.0\n", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="not a TSV\n", stderr="")

    monkeypatch.setattr(subprocess, "run", malformed_output)
    with pytest.raises(CrystalRuntimeError):
        OCRProvider().predict(image)


def test_advanced_export_uses_real_ocr_adapter() -> None:
    from crystal_runtime.providers.advanced import OCRProvider as exported
    from crystal_runtime.providers.ocr import OCRProvider as real

    assert exported is real


def test_ocr_engine_failure_publishes_error_not_pass() -> None:
    from unittest.mock import Mock

    from crystal_runtime.config import RuntimeConfig
    from crystal_runtime.contracts import ImageFrame
    from crystal_runtime.pipeline.continuous import ContinuousPipeline
    from crystal_runtime.providers.ocr import OCRProvider, OCRSettings

    image, _ = _image("gold.png")

    class FailingOCRPipeline:
        def run_frame(self, _frame, **_kwargs):
            OCRProvider(OCRSettings(executable=str(FIXTURES / "missing-tesseract"))).predict(image)

    class RecordingPublisher:
        camera_id = "camera-1"

        def __init__(self) -> None:
            self.calls = []

        def publish_result(self, result, **kwargs):
            self.calls.append((result, kwargs))

    publisher = RecordingPublisher()
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(),
        pipeline=FailingOCRPipeline(),
        source=Mock(),
        event_publisher=publisher,
    )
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
        assert len(publisher.calls) == 1
        evaluation = publisher.calls[0][1]["rule_evaluation"]
        assert evaluation["decision"] == "ERROR"
    finally:
        pipeline.close()


def test_custom_engine_settings_are_forwarded(monkeypatch) -> None:
    from crystal_runtime.providers.ocr import OCRProvider, OCRSettings

    image, _ = _image("gold.png")
    commands = []

    def fake_run(command, **kwargs):
        commands.append((command, kwargs))
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, stdout="tesseract 5.5.0\n", stderr="")
        return subprocess.CompletedProcess(
            command,
            0,
            stdout="level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    settings = OCRSettings(
        executable="custom-tesseract",
        language="eng+deu",
        timeout_seconds=2.5,
        confidence_threshold=0.7,
    )
    result = OCRProvider(settings).predict(image)
    recognition_command, recognition_kwargs = commands[-1]
    assert recognition_command[0] == "custom-tesseract"
    assert recognition_command[recognition_command.index("-l") + 1] == "eng+deu"
    assert recognition_kwargs["timeout"] == 2.5
    assert recognition_kwargs["shell"] is False
    assert result.confidence_threshold == 0.7
