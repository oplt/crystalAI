"""CLI error-path coverage for invalid invocations and inputs."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from crystal_runtime.cli import main as cli_main


def _image(tmp_path: Path) -> Path:
    path = tmp_path / "image.png"
    cv2.imwrite(str(path), np.zeros((64, 64, 3), dtype=np.uint8))
    return path


def test_cli_missing_image_returns_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = cli_main(["--image", str(tmp_path / "missing.png"), "--provider", "mock"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "does not exist" in captured.err


def test_cli_onnx_requires_model(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = cli_main(["--image", str(_image(tmp_path)), "--provider", "onnx"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "--model is required" in captured.err


def test_cli_rejects_invalid_threshold(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = cli_main(
        ["--image", str(_image(tmp_path)), "--provider", "mock", "--confidence", "1.5"]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "Error:" in captured.err
