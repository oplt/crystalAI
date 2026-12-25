from datetime import UTC, datetime
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.db.dependencies import get_db
from backend.modules.crystal.model_registry import router
from backend.modules.crystal.model_registry.schemas import CrystalModelVersionResponse
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal


def _version_response() -> CrystalModelVersionResponse:
    now = datetime.now(UTC)
    return CrystalModelVersionResponse(
        id="version-1",
        model_id="model-1",
        version="1.0.0",
        format="onnx",
        storage_key="crystal/models/project/model/1.0.0/model.onnx",
        checksum="checksum",
        metadata_json={},
        status="uploaded",
        validation_error=None,
        created_by_id="user-1",
        approved_by_id=None,
        approved_at=None,
        created_at=now,
        updated_at=now,
    )


def test_model_upload_is_bounded_before_service(monkeypatch) -> None:
    upload = AsyncMock(return_value=_version_response())
    monkeypatch.setattr(router.service, "upload_model_version", upload)
    monkeypatch.setattr(
        "backend.core.config.settings.STORAGE_MAX_OBJECT_BYTES", 8
    )
    app = FastAPI()
    app.include_router(router.router, prefix="/api/v1/crystal")
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        id="user-1",
        email="user@example.test",
        full_name="User",
        is_active=True,
        is_verified=True,
        is_admin=False,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/crystal/models/model-1/versions",
            data={"version": "1.0.0", "format": "onnx", "metadata": "{}"},
            files={"file": ("model.onnx", b"123456789", "application/octet-stream")},
        )

    assert response.status_code == 413
    upload.assert_not_awaited()
