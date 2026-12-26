"""Model-version lifecycle recovery regressions."""

import asyncio
import hashlib
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.model_registry import service
from backend.modules.crystal.model_registry.validation import ArtifactValidationResult
from fastapi import HTTPException


def _entity(*, status: str, updated_at: datetime):
    artifact = b"fixture-model"
    return SimpleNamespace(
        id="version-1",
        status=status,
        validation_error=None,
        storage_key="artifact",
        checksum=hashlib.sha256(artifact).hexdigest(),
        metadata_json={},
        updated_at=updated_at,
    ), artifact


def _install_validation(monkeypatch, entity, artifact):
    async def update_status(_db, current, **values):
        for key, value in values.items():
            setattr(current, key, value)
        return current

    monkeypatch.setattr(service, "_get_authorized_version", AsyncMock(return_value=entity))
    monkeypatch.setattr(service, "_update_version_status", update_status)
    monkeypatch.setattr(service, "_load_artifact", AsyncMock(return_value=artifact))
    monkeypatch.setattr(
        service,
        "validate_onnx_artifact_isolated",
        lambda *_args, **_kwargs: ArtifactValidationResult(valid=True),
    )
    monkeypatch.setattr(
        service, "settings", SimpleNamespace(CRYSTAL_MODEL_VALIDATION_LEASE_SECONDS=60)
    )


@pytest.mark.asyncio
async def test_stale_validating_version_can_be_revalidated(monkeypatch) -> None:
    entity, artifact = _entity(
        status="validating", updated_at=datetime.now(UTC) - timedelta(seconds=120)
    )
    _install_validation(monkeypatch, entity, artifact)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    updated = await service.validate_model_version(db, user_id="user", version_id=entity.id)

    assert updated.status == "ready"
    assert service._load_artifact.await_count == 1


@pytest.mark.asyncio
async def test_active_validation_is_not_replaced(monkeypatch) -> None:
    entity, artifact = _entity(status="validating", updated_at=datetime.now(UTC))
    _install_validation(monkeypatch, entity, artifact)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    with pytest.raises(HTTPException) as error:
        await service.validate_model_version(db, user_id="user", version_id=entity.id)

    assert error.value.status_code == 409
    service._load_artifact.assert_not_awaited()


@pytest.mark.asyncio
async def test_local_artifact_read_does_not_block_event_loop(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = Path.read_bytes
    target = tmp_path / "model.onnx"
    target.write_bytes(b"model")

    def blocked_read(path):
        entered.set()
        assert release.wait(5)
        return original(path)

    monkeypatch.setattr(service, "_LOCAL_FALLBACK_DIR", tmp_path)
    monkeypatch.setattr(service, "ObjectStorage", lambda: SimpleNamespace(is_configured=False))
    monkeypatch.setattr(Path, "read_bytes", blocked_read)
    task = asyncio.create_task(service._load_artifact("model.onnx"))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
    finally:
        release.set()
    assert await task == b"model"


@pytest.mark.asyncio
async def test_missing_local_artifact_returns_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_LOCAL_FALLBACK_DIR", tmp_path)
    monkeypatch.setattr(service, "ObjectStorage", lambda: SimpleNamespace(is_configured=False))
    with pytest.raises(HTTPException) as error:
        await service._load_artifact("missing.onnx")
    assert error.value.status_code == 404
