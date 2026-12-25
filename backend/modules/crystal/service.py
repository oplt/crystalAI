"""Use-case orchestration for the crystal inspection domain."""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.crystal.permissions import accessible_projects, authorize_project
from backend.modules.projects.public import ProjectAccessSummary

CrystalModuleKey = Literal[
    "stations",
    "cameras",
    "recipes",
    "inspections",
    "datasets",
    "training",
    "analytics",
]

PHASE_ONE_MODULES: tuple[tuple[CrystalModuleKey, bool], ...] = (
    ("stations", False),
    ("cameras", False),
    ("recipes", False),
    ("inspections", False),
    ("datasets", False),
    ("training", False),
    ("analytics", False),
)


@dataclass(frozen=True, slots=True)
class CrystalModuleAvailability:
    key: CrystalModuleKey
    available: bool


@dataclass(frozen=True, slots=True)
class CrystalOverview:
    project: ProjectAccessSummary | None
    projects: tuple[ProjectAccessSummary, ...]
    accessible_project_count: int
    modules: tuple[CrystalModuleAvailability, ...]


async def get_overview(
    db: AsyncSession,
    user_id: str,
    *,
    project_id: str | None = None,
) -> CrystalOverview:
    selected = await authorize_project(db, user_id, project_id) if project_id else None
    projects, total = await accessible_projects(
        db,
        user_id,
        limit=settings.CRYSTAL_OVERVIEW_PROJECT_LIMIT,
    )
    return CrystalOverview(
        project=selected,
        projects=tuple(projects),
        accessible_project_count=total,
        modules=tuple(
            CrystalModuleAvailability(key=key, available=available)
            for key, available in PHASE_ONE_MODULES
        ),
    )
