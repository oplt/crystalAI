from types import SimpleNamespace
from typing import ClassVar
from unittest import mock

import pytest
from backend.core.config import settings
from backend.modules.admin.settings import configuration as config_service
from backend.modules.admin.settings.config_metadata import CONFIG_EDITOR_KEYS
from backend.modules.admin.settings.schemas import ConfigEntryUpdate
from fastapi import HTTPException


class FakeSettingsRepository:
    """In-memory stand-in for the settings repository."""

    store: ClassVar[dict[str, str]] = {}

    def __init__(self, db):
        self.db = db

    async def list_all(self):
        return [
            SimpleNamespace(key=key, value=value, description=None)
            for key, value in self.store.items()
        ]

    async def get_by_key(self, key):
        if key not in self.store:
            return None
        return SimpleNamespace(key=key, value=self.store[key], description=None)

    async def create(self, key, value, description):
        self.store[key] = value
        return SimpleNamespace(key=key, value=value, description=description)


@pytest.fixture
def db(monkeypatch):
    FakeSettingsRepository.store = {}
    monkeypatch.setattr(config_service, "SettingsRepository", FakeSettingsRepository)
    monkeypatch.setattr(config_service, "invalidate_settings_config_cache", lambda: None)
    monkeypatch.setattr(config_service, "invalidate_settings_database_cache", mock.AsyncMock())
    monkeypatch.setattr(settings, "APP_ENV", "dev")
    return mock.Mock(flush=mock.AsyncMock())


@pytest.mark.asyncio
async def test_config_editor_rejects_unknown_keys_without_writing(db):
    with pytest.raises(HTTPException) as error:
        await config_service.SettingsConfigService.update_config_entries(
            db, [ConfigEntryUpdate(key="INJECTED_VALUE", value="x")]
        )

    assert error.value.status_code == 422
    assert FakeSettingsRepository.store == {}


@pytest.mark.asyncio
async def test_config_editor_exposes_only_allowed_settings(db):
    response = await config_service.SettingsConfigService._build_config_entries(db)

    assert [item.key for item in response.items] == list(CONFIG_EDITOR_KEYS)
    assert {item.key for item in response.items}.isdisjoint(
        {"DATABASE_URL", "JWT_SECRET", "SMTP_PASSWORD", "SENTRY_DSN", "STORAGE_BUCKET"}
    )


@pytest.mark.asyncio
async def test_config_editor_rejects_deployment_settings_without_writing(db):
    with pytest.raises(HTTPException) as error:
        await config_service.SettingsConfigService.update_config_entries(
            db, [ConfigEntryUpdate(key="DATABASE_URL", value="postgresql://unsafe")]
        )

    assert error.value.status_code == 422
    assert FakeSettingsRepository.store == {}


@pytest.mark.asyncio
async def test_config_editor_persists_values_and_reports_restart_policy(db):
    original_sender = settings.SMTP_FROM

    response = await config_service.SettingsConfigService.update_config_entries(
        db, [ConfigEntryUpdate(key="SMTP_FROM", value='quoted "value"')]
    )

    assert FakeSettingsRepository.store["SMTP_FROM"] == 'quoted "value"'
    # The runtime singleton is only changed by the startup overlay.
    assert original_sender == settings.SMTP_FROM
    assert not next(item for item in response.items if item.key == "SMTP_FROM").requires_restart
    assert (
        next(item.value for item in response.items if item.key == "SMTP_FROM") == 'quoted "value"'
    )


@pytest.mark.asyncio
async def test_config_editor_secret_mask_keeps_stored_value(db):
    fake_token = "KGAT_test_token_value"  # noqa: S105 - test fixture credential
    await config_service.SettingsConfigService.update_config_entries(
        db, [ConfigEntryUpdate(key="KAGGLE_API_TOKEN", value=fake_token)]
    )
    response = await config_service.SettingsConfigService.update_config_entries(
        db, [ConfigEntryUpdate(key="KAGGLE_API_TOKEN", value="********")]
    )

    assert FakeSettingsRepository.store["KAGGLE_API_TOKEN"] == fake_token
    assert (
        next(item.value for item in response.items if item.key == "KAGGLE_API_TOKEN") == "********"
    )


@pytest.mark.asyncio
async def test_config_editor_is_disabled_in_production(db, monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")

    with pytest.raises(HTTPException) as error:
        await config_service.SettingsConfigService.update_config_entries(
            db, [ConfigEntryUpdate(key="SMTP_FROM", value="changed@example.com")]
        )

    assert error.value.status_code == 403
    assert FakeSettingsRepository.store == {}


@pytest.mark.asyncio
async def test_config_validation_error_does_not_echo_submitted_value(db):
    submitted_value = "not-a-number"

    with pytest.raises(HTTPException) as error:
        await config_service.SettingsConfigService.update_config_entries(
            db, [ConfigEntryUpdate(key="STORAGE_MAX_OBJECT_BYTES", value=submitted_value)]
        )

    assert error.value.status_code == 422
    assert submitted_value not in str(error.value.detail)
    assert FakeSettingsRepository.store == {}
