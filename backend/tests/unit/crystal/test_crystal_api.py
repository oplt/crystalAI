from unittest.mock import AsyncMock

import pytest
from backend.api.project_errors import register_project_exception_handler
from backend.core.db.dependencies import get_db
from backend.core.errors import register_exception_handlers
from backend.modules.crystal import router as crystal_router
from backend.modules.crystal import service as crystal_service
from backend.modules.crystal.service import (
    CrystalModuleAvailability,
    CrystalOverview,
    get_overview,
)
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal
from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from backend.modules.projects.public import ProjectAccessSummary
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)
    register_project_exception_handler(app)
    app.include_router(crystal_router.router, prefix="/api/v1/crystal")
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        id="user-1",
        email="user@example.test",
        full_name="User",
        is_active=True,
        is_verified=True,
        is_admin=False,
    )
    return app


def test_status_reports_module_available() -> None:
    with TestClient(_app()) as client:
        response = client.get("/api/v1/crystal/status")

    assert response.status_code == 200
    assert response.json() == {"status": "available"}


def test_status_requires_authentication() -> None:
    app = _app()
    app.dependency_overrides.pop(get_current_principal)

    with TestClient(app) as client:
        response = client.get("/api/v1/crystal/status")

    assert response.status_code == 401


def test_overview_rejects_inaccessible_project(monkeypatch) -> None:
    monkeypatch.setattr(
        crystal_service,
        "authorize_project",
        AsyncMock(side_effect=ProjectError(ProjectErrorCode.PROJECT_ACCESS_DENIED)),
    )

    with TestClient(_app()) as client:
        response = client.get("/api/v1/crystal/overview", params={"project_id": "other-project"})

    assert response.status_code == 403
    assert response.json()["detail"] == "Project access denied"


def test_overview_returns_authorized_project_scope(monkeypatch) -> None:
    project = ProjectAccessSummary(id="project-1", name="Factory A")
    monkeypatch.setattr(
        crystal_service,
        "authorize_project",
        AsyncMock(return_value=project),
    )
    monkeypatch.setattr(
        crystal_service,
        "accessible_projects",
        AsyncMock(return_value=([project], 1)),
    )

    with TestClient(_app()) as client:
        response = client.get("/api/v1/crystal/overview", params={"project_id": "project-1"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["project"] == {"id": "project-1", "name": "Factory A"}
    assert payload["projects"] == [{"id": "project-1", "name": "Factory A"}]
    assert payload["accessible_project_count"] == 1
    assert all(module["available"] is False for module in payload["modules"])


@pytest.mark.asyncio
async def test_get_overview_returns_bounded_accessible_projects(monkeypatch) -> None:
    monkeypatch.setattr(crystal_service.settings, "CRYSTAL_OVERVIEW_PROJECT_LIMIT", 25)
    accessible = AsyncMock(
        return_value=([ProjectAccessSummary(id="project-1", name="Factory A")], 3)
    )
    monkeypatch.setattr(crystal_service, "accessible_projects", accessible)

    overview = await get_overview(AsyncMock(), "user-1")

    assert overview.project is None
    assert overview.accessible_project_count == 3
    assert len(overview.projects) == 1
    accessible.assert_awaited_once()
    assert accessible.await_args.kwargs == {"limit": 25}


def test_overview_response_uses_shared_contract(monkeypatch) -> None:
    monkeypatch.setattr(
        crystal_service,
        "get_overview",
        AsyncMock(
            return_value=CrystalOverview(
                project=None,
                projects=(),
                accessible_project_count=0,
                modules=(CrystalModuleAvailability(key="stations", available=False),),
            )
        ),
    )

    with TestClient(_app()) as client:
        response = client.get("/api/v1/crystal/overview")

    assert response.status_code == 200
    assert response.json() == {
        "project": None,
        "projects": [],
        "accessible_project_count": 0,
        "modules": [{"key": "stations", "available": False}],
    }
