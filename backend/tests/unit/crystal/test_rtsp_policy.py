from types import SimpleNamespace

import pytest
from backend.core.config import Settings
from backend.modules.crystal.cameras import service
from fastapi import HTTPException


def _use_policy(
    monkeypatch: pytest.MonkeyPatch,
    *,
    endpoints: list[str],
    networks: list[str],
    egress_policy: str | None = "CAMERA_NETWORK_ONLY",
) -> None:
    monkeypatch.setattr(
        service,
        "settings",
        SimpleNamespace(
            CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS=endpoints,
            CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS=networks,
            CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY=egress_policy,
        ),
    )


def _settings(**overrides):
    values = {
        "DATABASE_URL": "postgresql+asyncpg://test@localhost/test",
        "REDIS_URL": "redis://localhost:6379/0",
        "JWT_SECRET": "local-dev-only-change-me-not-for-production-use",
        "JWT_ALGORITHM": "HS256",
        "ACCESS_TOKEN_EXPIRE_MINUTES": 15,
        "REFRESH_TOKEN_EXPIRE_DAYS": 7,
    }
    values.update(overrides)
    return Settings(**values)


def test_rtsp_registration_accepts_exact_allowlisted_endpoint(monkeypatch) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://192.168.1.10:8554/live"],
        networks=["192.168.1.10/32"],
    )
    config = {"url": "rtsp://192.168.1.10:8554/live"}

    assert service._camera_source_config("rtsp", config) == config


def test_rtsp_registration_normalizes_surrounding_whitespace(monkeypatch) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://192.168.1.10:8554/live"],
        networks=["192.168.1.10/32"],
    )

    assert service._camera_source_config("rtsp", {"url": "  rtsp://192.168.1.10:8554/live  "}) == {
        "url": "rtsp://192.168.1.10:8554/live"
    }


def test_rtsp_registration_rejects_unlisted_endpoint_path(monkeypatch) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://192.168.1.10:8554/live"],
        networks=["192.168.1.10/32"],
    )

    with pytest.raises(HTTPException) as error:
        service._camera_source_config("rtsp", {"url": "rtsp://192.168.1.10:8554/other"})

    assert error.value.status_code == 422


def test_rtsp_registration_rejects_address_outside_allowed_network(monkeypatch) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://192.168.1.11:8554/live"],
        networks=["192.168.1.10/32"],
    )

    with pytest.raises(HTTPException) as error:
        service._camera_source_config("rtsp", {"url": "rtsp://192.168.1.11:8554/live"})

    assert error.value.status_code == 422


def test_rtsp_hostname_uses_operator_approved_network(monkeypatch) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://camera.local:8554/live"],
        networks=["192.168.1.10/32"],
    )
    config = {"url": "rtsp://camera.local:8554/live"}

    assert service._camera_source_config("rtsp", config) == config


def test_rtsp_settings_share_runtime_json_policy_format() -> None:
    config = _settings(
        CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS='["rtsp://192.168.1.10:8554/live"]',
        CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS='["192.168.1.10/32"]',
        CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY="CAMERA_NETWORK_ONLY",
    )

    assert config.CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS == ["rtsp://192.168.1.10:8554/live"]
    assert config.CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS == ["192.168.1.10/32"]
    assert config.CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY == "CAMERA_NETWORK_ONLY"


@pytest.mark.parametrize(
    "config",
    [
        {"url": "rtsps://192.168.1.10:8554/live"},
        {"url": "rtsp://user:secret@192.168.1.10:8554/live"},
        {"url": "rtsp://8.8.8.8/live"},
        {"url": "rtsp://192.168.1.10:8554/live?token=secret"},
        {"url": "rtsp://192.168.1.10:8554/live", "password": "secret"},
    ],
)
def test_rtsp_policy_does_not_bypass_source_validation(monkeypatch, config) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://192.168.1.10:8554/live"],
        networks=["192.168.1.10/32"],
    )

    with pytest.raises(HTTPException) as error:
        service._camera_source_config("rtsp", config)

    assert error.value.status_code == 422


def test_rtsp_registration_requires_egress_policy_declaration(monkeypatch) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://192.168.1.10:8554/live"],
        networks=["192.168.1.10/32"],
        egress_policy="",
    )

    with pytest.raises(HTTPException) as error:
        service._camera_source_config("rtsp", {"url": "rtsp://192.168.1.10:8554/live"})

    assert error.value.status_code == 501


def test_rtsp_registration_treats_none_egress_policy_as_missing(monkeypatch) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://192.168.1.10:8554/live"],
        networks=["192.168.1.10/32"],
        egress_policy=None,
    )

    with pytest.raises(HTTPException) as error:
        service._camera_source_config("rtsp", {"url": "rtsp://192.168.1.10:8554/live"})

    assert error.value.status_code == 501


def test_rtsp_registration_rejects_unrestricted_operator_network(monkeypatch) -> None:
    _use_policy(
        monkeypatch,
        endpoints=["rtsp://192.168.1.10:8554/live"],
        networks=["0.0.0.0/0"],
    )

    with pytest.raises(HTTPException) as error:
        service._camera_source_config("rtsp", {"url": "rtsp://192.168.1.10:8554/live"})

    assert error.value.status_code == 501
