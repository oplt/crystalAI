"""Authorization policies for the crystal inspection domain.

Crystal inherits project membership authorization from the projects module and
never trusts a project identifier supplied by the client without checking it.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from backend.modules.projects.public import (
    ProjectAccessSummary,
    ensure_project_access,
    list_accessible_projects,
)
from backend.modules.projects.repository import ProjectsRepository


async def authorize_project(
    db: AsyncSession, user_id: str, project_id: str, *, editor: bool = False
) -> ProjectAccessSummary:
    access = await ensure_project_access(db, user_id, project_id)
    if editor:
        membership = await ProjectsRepository(db).get_membership(project_id, user_id)
        if membership is None or membership.role not in {"owner", "editor"}:
            raise ProjectError(ProjectErrorCode.EDITOR_REQUIRED)
    return access


async def accessible_projects(
    db: AsyncSession, user_id: str, *, limit: int, offset: int = 0
) -> tuple[list[ProjectAccessSummary], int]:
    return await list_accessible_projects(db, user_id, limit=limit, offset=offset)
