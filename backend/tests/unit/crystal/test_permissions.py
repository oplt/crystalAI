from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from backend.modules.crystal.permissions import authorize_project
from backend.modules.projects.errors import ProjectError, ProjectErrorCode


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["owner", "editor"])
async def test_authorize_project_editor_allows_mutation_roles(role: str) -> None:
    db = AsyncMock()
    access = SimpleNamespace(id="project-1", name="Project")
    with (
        patch(
            "backend.modules.crystal.permissions.ensure_project_access",
            new=AsyncMock(return_value=access),
        ),
        patch(
            "backend.modules.projects.repository.ProjectsRepository.get_membership",
            new=AsyncMock(return_value=SimpleNamespace(role=role)),
        ),
    ):
        assert await authorize_project(db, "user-1", "project-1", editor=True) is access


@pytest.mark.asyncio
async def test_authorize_project_editor_rejects_viewer() -> None:
    db = AsyncMock()
    with (
        patch(
            "backend.modules.crystal.permissions.ensure_project_access",
            new=AsyncMock(return_value=SimpleNamespace(id="project-1", name="Project")),
        ),
        patch(
            "backend.modules.projects.repository.ProjectsRepository.get_membership",
            new=AsyncMock(return_value=SimpleNamespace(role="viewer")),
        ),
    ):
        with pytest.raises(ProjectError) as exc_info:
            await authorize_project(db, "user-1", "project-1", editor=True)

    assert exc_info.value.code == ProjectErrorCode.EDITOR_REQUIRED
