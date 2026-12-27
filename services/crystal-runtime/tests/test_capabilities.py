"""Capability probe coverage for engine and storage reporting."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from crystal_runtime import capabilities
from crystal_runtime.capabilities import probe_ocr, probe_runtime
from crystal_runtime.cli import main as cli_main
from crystal_runtime.config import RuntimeConfig
from crystal_runtime.exceptions import OCRError
from crystal_runtime.providers.ocr import OCRProvider, OCRSettings


def test_missing_ocr_engine_reports_unavailable_reason(tmp_path: Path) -> None:
    capability = probe_ocr(OCRSettings(executable=str(tmp_path / "missing-tesseract")))

    assert capability.available is False
    assert "unavailable" in (capability.reason or "").lower()
    assert "was not found" in (capability.reason or "")


def test_missing_ffmpeg_decoder_reports_unavailable_reason(tmp_path: Path) -> None:
    assert hasattr(capabilities, "probe_ffmpeg")
    capability = capabilities.probe_ffmpeg(executable=str(tmp_path / "missing-ffmpeg"))

    assert capability.available is False
    assert "unavailable" in (capability.reason or "").lower()
    assert "was not found" in (capability.reason or "")


def test_runtime_capabilities_include_configured_decoder(tmp_path: Path) -> None:
    config = RuntimeConfig(rtsp_decoder_path=str(tmp_path / "missing-ffmpeg"))

    capabilities = probe_runtime(config)

    assert capabilities.engines["ffmpeg"].available is False
    assert "missing-ffmpeg" in (capabilities.engines["ffmpeg"].reason or "")


def test_missing_ocr_language_is_an_unavailable_reason(tmp_path: Path, monkeypatch) -> None:
    executable = tmp_path / "tesseract"
    executable.write_text("#!/bin/sh\n")
    executable.chmod(0o755)

    def fake_run(command, **_kwargs):
        if "--version" in command:
            return subprocess.CompletedProcess(command, 0, stdout="tesseract 5.5.0\n", stderr="")
        return subprocess.CompletedProcess(
            command,
            0,
            stdout='List of available languages in "/usr/share/tessdata/" (1):\neng\n',
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    capability = probe_ocr(OCRSettings(executable=str(executable), language="eng+deu"))

    assert capability.available is False
    assert capability.version == "tesseract 5.5.0"
    assert "deu" in (capability.reason or "")
    assert "not installed" in (capability.reason or "")


def test_runtime_capabilities_report_storage_and_engines(tmp_path: Path) -> None:
    config = RuntimeConfig(
        event_buffer_dir=tmp_path / "spool",
        cache_dir=tmp_path / "cache",
    )
    capabilities = probe_runtime(config)

    assert capabilities.engines["onnx"].available is True
    assert capabilities.storage["spool"].available is True
    assert capabilities.storage["cache"].available is True


def test_continuous_confined_rtsp_fails_before_capture_when_decoder_is_missing(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    class FakePipeline:
        def __init__(self, **_kwargs) -> None:
            self.health = SimpleNamespace()

        def start(self) -> None:
            pass

        def wait(self) -> bool:
            return True

        def close(self) -> None:
            pass

    monkeypatch.setattr("crystal_runtime.cli.ContinuousPipeline", FakePipeline)
    url = "rtsp://192.168.1.10:8554/live"
    exit_code = cli_main(
        [
            "--continuous",
            "--rtsp",
            url,
            "--rtsp-allowed-endpoint",
            url,
            "--rtsp-allowed-ip",
            "192.168.1.10/32",
            "--rtsp-egress-policy",
            "test-camera-egress",
            "--rtsp-decoder",
            str(tmp_path / "missing-ffmpeg"),
        ]
    )

    assert exit_code == 1
    error = capsys.readouterr().err
    assert "missing-ffmpeg" in error
    assert "unavailable" in error.lower()


def test_capabilities_cli_honors_decoder_override(tmp_path: Path, capsys) -> None:
    missing = tmp_path / "missing-ffmpeg"
    exit_code = cli_main(["--capabilities", "--rtsp-decoder", str(missing)])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["engines"]["ffmpeg"]["available"] is False
    assert str(missing) in (payload["engines"]["ffmpeg"]["reason"] or "")


def test_manifest_ocr_probe_uses_requested_language(monkeypatch) -> None:
    import crystal_runtime.cli as cli_module
    from crystal_runtime.stage_manifest import StageExecutionManifest

    assert hasattr(cli_module, "_validate_manifest_ocr")
    observed = []

    def fake_probe(settings):
        observed.append(settings.language)
        return capabilities.EngineCapability(name="ocr", available=True)

    monkeypatch.setattr(cli_module, "probe_ocr", fake_probe)
    manifest = StageExecutionManifest.model_validate(
        {
            "contract_version": "1.0",
            "recipe_version_id": "recipe-v1",
            "model_id": "fixture-model",
            "model_version": "fixture-v1",
            "model_version_id": "model-version",
            "stages": [{"provider": "ocr", "options": {"language": "deu"}}],
        }
    )

    cli_module._validate_manifest_ocr(manifest)

    assert observed == ["deu"]


def test_ocr_provider_missing_engine_raises_explicit_error(tmp_path: Path) -> None:
    provider = OCRProvider(OCRSettings(executable=str(tmp_path / "missing-tesseract")))
    with pytest.raises(OCRError, match="OCR engine unavailable"):
        provider.predict(np.zeros((16, 16, 3), dtype=np.uint8))


def test_capabilities_cli_prints_unavailable_reason(tmp_path: Path, capsys) -> None:
    exit_code = cli_main(
        [
            "--capabilities",
            "--event-buffer-dir",
            str(tmp_path / "spool"),
            "--cache-dir",
            str(tmp_path / "cache"),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["engines"]["onnx"]["available"] is True
    assert payload["storage"]["spool"]["available"] is True
    assert payload["storage"]["cache"]["available"] is True
    assert "ocr" in payload["engines"]
