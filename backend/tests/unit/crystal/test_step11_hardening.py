import pytest
from backend.core.config import settings
from backend.modules.crystal.cameras.service import (
    _camera_source_config,
    _camera_status_from_runtime,
)
from backend.modules.crystal.hardening import production_readiness
from fastapi import HTTPException


def test_rtsp_source_rejects_public_ip_and_embedded_credentials(monkeypatch) -> None:
    # Without an operator policy, live registration remains fail-closed.
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS", [])
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS", [])
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY", None)
    with pytest.raises(HTTPException) as error:
        _camera_source_config(
            "rtsp",
            {"url": "rtsp://camera.local:8554/live"},
        )
    assert error.value.status_code == 501

    with pytest.raises(HTTPException):
        _camera_source_config(
            "rtsp",
            {"url": "rtsp://camera:secret@8.8.8.8:8554/live"},
        )
    with pytest.raises(HTTPException):
        _camera_source_config(
            "rtsp",
            {"url": "rtsp://camera.example.com:8554/live"},
        )


def test_usb_source_is_bounded() -> None:
    assert _camera_source_config("usb", {"device": 0}) == {"device": 0}

    with pytest.raises(HTTPException):
        _camera_source_config("usb", {"device": 999})


def test_readiness_is_truthful_about_unvalidated_hardware() -> None:
    readiness = production_readiness()

    assert readiness["status"] == "unvalidated"
    assert "hardware_benchmarks" in readiness["unvalidated"]
    assert "gpu_profile" in readiness["unvalidated"]


def test_runtime_status_is_normalized_to_camera_lifecycle() -> None:
    assert _camera_status_from_runtime("running") == "active"
    assert _camera_status_from_runtime("reconnecting") == "offline"
    assert _camera_status_from_runtime("error") == "error"
    # A normal runtime shutdown must allow the same bearer to reconnect later.
    assert _camera_status_from_runtime("stopped") == "offline"
