"""HTTP contract tests for the Step 7 camera control plane."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.core.db.dependencies import get_db
from backend.modules.crystal.cameras import router as camera_router
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal
from fastapi import FastAPI
from fastapi.testclient import TestClient

JPEG = b"\xff\xd8\xff\xe0preview\xff\xd9"


def _camera_entity():
    now = datetime.now(UTC)
    return SimpleNamespace(
        id="camera-1",
        project_id="project-1",
        station_id="station-1",
        name="Line 1",
        source_type="mp4",
        source_config_json={"path": "line-1.mp4"},
        status="active",
        last_heartbeat_at=None,
        preview_updated_at=None,
        created_at=now,
        updated_at=now,
    )


class _Service:
    def __init__(self):
        self.registration = None
        self.preview_camera = None

    async def register_runtime(self, **values):
        self.registration = values
        return SimpleNamespace(id="camera-1"), "raw-one-time-token"

    async def get_camera(self, **values):
        self.preview_camera = values
        return _camera_entity()

    async def get_preview(self, _camera):
        return JPEG


def _client(monkeypatch, service):
    monkeypatch.setattr(camera_router, "CameraService", lambda _db: service)
    app = FastAPI()
    app.include_router(camera_router.router, prefix="/api/v1/crystal")
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        id="user-1",
        email="user@example.test",
        full_name="User",
        is_active=True,
        is_verified=True,
        is_admin=False,
    )
    return TestClient(app)


def test_runtime_recipe_requires_bearer_authentication(monkeypatch) -> None:
    with _client(monkeypatch, _Service()) as client:
        response = client.get("/api/v1/crystal/cameras/runtime/recipe")

    assert response.status_code == 401


def test_registration_returns_camera_id_and_one_time_token(monkeypatch) -> None:
    service = _Service()
    with _client(monkeypatch, service) as client:
        response = client.post(
            "/api/v1/crystal/cameras/runtime/register",
            json={
                "project_id": "project-1",
                "station_id": "station-1",
                "name": "Line 1",
                "source_type": "mp4",
                "source_config": {"path": "line-1.mp4"},
            },
        )

    assert response.status_code == 201
    assert response.json() == {"camera_id": "camera-1", "token": "raw-one-time-token"}
    assert service.registration["user_id"] == "user-1"


def test_preview_is_an_authenticated_private_jpeg_response(monkeypatch) -> None:
    service = _Service()
    with _client(monkeypatch, service) as client:
        response = client.get("/api/v1/crystal/cameras/camera-1/preview")

    assert response.status_code == 200
    assert response.content == JPEG
    assert response.headers["content-type"].startswith("image/jpeg")
    assert response.headers["cache-control"].startswith("private, max-age=")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert service.preview_camera["user_id"] == "user-1"


def test_camera_detail_uses_browser_authentication_and_response_contract(monkeypatch) -> None:
    service = _Service()
    with _client(monkeypatch, service) as client:
        response = client.get("/api/v1/crystal/cameras/camera-1")

    assert response.status_code == 200
    assert response.json()["id"] == "camera-1"
    assert response.json()["source_type"] == "mp4"
    assert response.json()["source_config_json"] == {"path": "line-1.mp4"}
    assert service.preview_camera["user_id"] == "user-1"


@pytest.mark.asyncio
async def test_user_authentication_accepts_bearer_access_token_for_runtime_registration(
    monkeypatch,
) -> None:
    from backend.modules.identity import dependencies

    user = SimpleNamespace(is_verified=True)

    async def authenticate(token, _db):
        assert token == "user-access-token"
        return user

    monkeypatch.setattr(dependencies, "_get_authenticated_user", authenticate)
    monkeypatch.setattr(dependencies.settings, "REQUIRE_EMAIL_VERIFICATION", False)

    result = await dependencies.get_current_user(
        access_token=None,
        authorization="Bearer user-access-token",
        db=object(),
    )

    assert result is user
