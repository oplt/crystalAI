"""Authorization policies for the crystal inspection domain.

Crystal inherits project membership authorization from the projects module and
never trusts a project identifier supplied by the client without checking it.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.projects.public import (
    ProjectAccessSummary,
    ensure_project_access,
    list_accessible_projects,
)


async def authorize_project(
    db: AsyncSession, user_id: str, project_id: str
) -> ProjectAccessSummary:
    return await ensure_project_access(db, user_id, project_id)


async def accessible_projects(
    db: AsyncSession, user_id: str, *, limit: int
) -> tuple[list[ProjectAccessSummary], int]:
    return await list_accessible_projects(db, user_id, limit=limit)
