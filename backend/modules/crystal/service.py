"""Use-case orchestration for the crystal inspection domain."""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.permissions import authorize_crystal_operator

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
    ("stations", True),
    ("cameras", True),
    ("recipes", True),
    ("inspections", True),
    ("datasets", True),
    ("training", True),
    ("analytics", False),
)


@dataclass(frozen=True, slots=True)
class CrystalModuleAvailability:
    key: CrystalModuleKey
    available: bool


@dataclass(frozen=True, slots=True)
class CrystalOverview:
    modules: tuple[CrystalModuleAvailability, ...]


async def get_overview(
    db: AsyncSession,
    user_id: str,
) -> CrystalOverview:
    await authorize_crystal_operator(db, user_id)
    return CrystalOverview(
        modules=tuple(
            CrystalModuleAvailability(key=key, available=available)
            for key, available in PHASE_ONE_MODULES
        ),
    )
