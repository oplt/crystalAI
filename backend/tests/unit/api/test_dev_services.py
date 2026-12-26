import pytest
from backend.api.dev_services import require_dev_services
from backend.core.config import settings
from fastapi import HTTPException


def test_dev_service_routes_require_explicit_local_enable(monkeypatch) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "dev")
    monkeypatch.setattr(settings, "DEV_SERVICES_ENABLED", False)
    with pytest.raises(HTTPException) as error:
        require_dev_services()
    assert error.value.status_code == 404


def test_dev_service_routes_reject_staging(monkeypatch) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "staging")
    monkeypatch.setattr(settings, "DEV_SERVICES_ENABLED", True)
    with pytest.raises(HTTPException) as error:
        require_dev_services()
    assert error.value.status_code == 404


def test_dev_service_routes_allow_explicit_local(monkeypatch) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "local")
    monkeypatch.setattr(settings, "DEV_SERVICES_ENABLED", True)
    require_dev_services()


def test_dev_service_routes_reject_production(monkeypatch) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "DEV_SERVICES_ENABLED", True)
    with pytest.raises(HTTPException) as error:
        require_dev_services()
    assert error.value.status_code == 404
