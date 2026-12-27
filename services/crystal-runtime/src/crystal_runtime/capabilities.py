"""Startup capability probes for runtime engines and writable storage directories."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from crystal_runtime.config import RuntimeConfig
from crystal_runtime.providers.ocr import OCRSettings

_LANGUAGE_SPLIT = re.compile(r"[+]")


class EngineCapability(BaseModel):
    """Availability and version of one runtime inference engine."""

    name: str
    available: bool
    version: str | None = None
    reason: str | None = None


class StorageCapability(BaseModel):
    """Availability of one configured runtime storage directory."""

    name: str
    path: str | None = None
    available: bool
    reason: str | None = None


class RuntimeCapabilities(BaseModel):
    """Structured capability report returned at startup and by the CLI probe."""

    contract_version: Literal["1.0"] = "1.0"
    engines: dict[str, EngineCapability] = Field(default_factory=dict)
    storage: dict[str, StorageCapability] = Field(default_factory=dict)
    unavailable_reasons: list[str] = Field(default_factory=list)


def _resolve_executable(executable: str) -> str | None:
    candidate = Path(executable)
    if candidate.is_absolute() or os.sep in executable:
        return str(candidate) if candidate.is_file() else None
    return shutil.which(executable)


def probe_onnx() -> EngineCapability:
    """Probe ONNX Runtime and its CPU execution provider."""
    try:
        import onnxruntime as ort
    except Exception as exc:  # pragma: no cover - dependency is always installed in tests
        return EngineCapability(
            name="onnx",
            available=False,
            reason=f"ONNX engine unavailable: {exc}",
        )
    try:
        providers = ort.get_available_providers()
    except Exception as exc:  # pragma: no cover - defensive runtime probe
        return EngineCapability(
            name="onnx",
            available=False,
            reason=f"ONNX engine unavailable: could not query execution providers: {exc}",
        )
    if "CPUExecutionProvider" not in providers:
        return EngineCapability(
            name="onnx",
            available=False,
            reason="ONNX engine unavailable: CPUExecutionProvider is not available.",
        )
    return EngineCapability(
        name="onnx",
        available=True,
        version=str(getattr(ort, "__version__", "unknown")),
    )


def probe_ffmpeg(executable: str = "ffmpeg") -> EngineCapability:
    """Probe the bounded decoder used by confined RTSP acquisition."""
    resolved = _resolve_executable(executable)
    if resolved is None:
        return EngineCapability(
            name="ffmpeg",
            available=False,
            reason=(f"RTSP decoder unavailable: FFmpeg executable '{executable}' was not found."),
        )
    try:
        version_run = _run_probe([resolved, "-hide_banner", "-version"], 5.0)
    except (OSError, subprocess.SubprocessError) as exc:
        return EngineCapability(
            name="ffmpeg",
            available=False,
            reason=f"RTSP decoder unavailable: could not execute FFmpeg '{executable}': {exc}",
        )
    if version_run.returncode != 0:
        detail = (version_run.stderr or "").strip()[:200]
        reason = "RTSP decoder unavailable: FFmpeg version query failed."
        if detail:
            reason = f"{reason} {detail}"
        return EngineCapability(name="ffmpeg", available=False, reason=reason)
    lines = (version_run.stdout or "").strip().splitlines()
    if not lines or not lines[0].strip():
        return EngineCapability(
            name="ffmpeg",
            available=False,
            reason="RTSP decoder unavailable: FFmpeg returned no decoder version.",
        )
    return EngineCapability(name="ffmpeg", available=True, version=lines[0].strip()[:256])


def _run_probe(command: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        timeout=timeout,
        check=False,
        shell=False,
        text=True,
    )


def _installed_languages(output: str) -> set[str]:
    languages: set[str] = set()
    for line in output.splitlines():
        value = line.strip()
        if not value or value.startswith("List of available languages"):
            continue
        if ":" in value:
            continue
        languages.add(value)
    return languages


def probe_ocr(settings: OCRSettings | None = None) -> EngineCapability:
    """Probe the Tesseract executable and requested language data."""
    selected = settings or OCRSettings()
    resolved = _resolve_executable(selected.executable)
    if resolved is None:
        return EngineCapability(
            name="ocr",
            available=False,
            reason=(
                f"OCR engine unavailable: Tesseract executable '{selected.executable}' "
                "was not found."
            ),
        )
    timeout = min(selected.timeout_seconds, 10.0)
    try:
        version_run = _run_probe([resolved, "--version"], timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return EngineCapability(
            name="ocr",
            available=False,
            reason=(
                f"OCR engine unavailable: could not execute Tesseract '{selected.executable}': "
                f"{exc}"
            ),
        )
    if version_run.returncode != 0:
        detail = (version_run.stderr or "").strip()[:200]
        reason = "OCR engine unavailable: Tesseract version query failed."
        if detail:
            reason = f"{reason} {detail}"
        return EngineCapability(name="ocr", available=False, reason=reason)
    lines = (version_run.stdout or "").strip().splitlines()
    if not lines or not lines[0].strip():
        return EngineCapability(
            name="ocr",
            available=False,
            reason="OCR engine unavailable: Tesseract returned no engine version.",
        )
    version = lines[0].strip()[:256]
    try:
        languages_run = _run_probe([resolved, "--list-langs"], timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return EngineCapability(
            name="ocr",
            available=False,
            reason=f"OCR engine unavailable: could not list Tesseract languages: {exc}",
        )
    if languages_run.returncode != 0:
        detail = (languages_run.stderr or "").strip()[:200]
        reason = "OCR engine unavailable: Tesseract language query failed."
        if detail:
            reason = f"{reason} {detail}"
        return EngineCapability(name="ocr", available=False, version=version, reason=reason)
    output = f"{languages_run.stdout or ''}\n{languages_run.stderr or ''}"
    installed = _installed_languages(output)
    requested = [item for item in _LANGUAGE_SPLIT.split(selected.language) if item]
    missing = sorted(item for item in requested if item not in installed)
    if missing:
        return EngineCapability(
            name="ocr",
            available=False,
            version=version,
            reason=(
                "OCR language data unavailable: Tesseract language data "
                f"{', '.join(missing)} is not installed."
            ),
        )
    return EngineCapability(
        name="ocr",
        available=True,
        version=version,
        reason=None,
    )


def _probe_directory(name: str, path: Path | None) -> StorageCapability:
    if path is None:
        return StorageCapability(name=name, path=None, available=True)
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".capability-{os.getpid()}-{uuid4().hex}"
        try:
            probe.write_bytes(b"ok")
        finally:
            probe.unlink(missing_ok=True)
    except OSError as exc:
        return StorageCapability(
            name=name,
            path=str(path),
            available=False,
            reason=f"{name} directory '{path}' is not writable: {exc}",
        )
    return StorageCapability(name=name, path=str(path), available=True)


def probe_storage(config: RuntimeConfig | None = None) -> dict[str, StorageCapability]:
    """Probe configured spool and cache directories for write access."""
    selected = config or RuntimeConfig()
    return {
        "spool": _probe_directory("spool", selected.event_buffer_dir),
        "cache": _probe_directory("cache", selected.cache_dir),
    }


def prepare_runtime_directories(config: RuntimeConfig) -> None:
    """Create configured runtime directories and route temp files to the cache."""
    if config.event_buffer_dir is not None:
        config.event_buffer_dir.mkdir(parents=True, exist_ok=True)
    if config.cache_dir is not None:
        config.cache_dir.mkdir(parents=True, exist_ok=True)
        tempfile.tempdir = str(config.cache_dir)


def probe_runtime(
    config: RuntimeConfig | None = None,
    *,
    ocr_settings: OCRSettings | None = None,
    include_storage: bool = True,
) -> RuntimeCapabilities:
    """Return engine and storage capability state with explicit unavailable reasons."""
    selected = config or RuntimeConfig()
    engines = {
        "onnx": probe_onnx(),
        "ocr": probe_ocr(ocr_settings),
        "ffmpeg": probe_ffmpeg(selected.rtsp_decoder_path),
    }
    storage = probe_storage(selected) if include_storage else {}
    unavailable = [
        f"{name}: {capability.reason}"
        for name, capability in engines.items()
        if not capability.available and capability.reason
    ]
    unavailable.extend(
        f"{name}: {capability.reason}"
        for name, capability in storage.items()
        if not capability.available and capability.reason
    )
    return RuntimeCapabilities(
        engines=engines,
        storage=storage,
        unavailable_reasons=unavailable,
    )


__all__ = [
    "EngineCapability",
    "RuntimeCapabilities",
    "StorageCapability",
    "prepare_runtime_directories",
    "probe_ffmpeg",
    "probe_ocr",
    "probe_onnx",
    "probe_runtime",
    "probe_storage",
]
