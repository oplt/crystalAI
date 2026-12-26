"""Use-case orchestration and evidence-based capability evaluation for Crystal."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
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
CrystalCapabilityState = Literal["available", "degraded", "disabled", "unvalidated"]


@dataclass(frozen=True, slots=True)
class CrystalModuleAvailability:
    key: CrystalModuleKey
    available: bool
    state: CrystalCapabilityState
    eligible_for_production: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class CrystalOverview:
    modules: tuple[CrystalModuleAvailability, ...]


def _training_capability() -> CrystalModuleAvailability:
    configured_python = (getattr(settings, "CRYSTAL_TRAINING_PYTHON", "") or "").strip()
    weights_dir = (getattr(settings, "CRYSTAL_TRAINING_WEIGHTS_DIR", "") or "").strip()
    python_ready = bool(
        configured_python
        and Path(configured_python).is_file()
        and os.access(configured_python, os.X_OK)
    )
    weights_ready = bool(weights_dir and Path(weights_dir).is_dir())
    if python_ready and weights_ready:
        return CrystalModuleAvailability(
            key="training",
            available=True,
            state="available",
            eligible_for_production=False,
            reason=(
                "Isolated trainer interpreter and preinstalled weights are configured; "
                "external package export/import is also available. Production eligibility "
                "requires target-hardware validation."
            ),
        )
    return CrystalModuleAvailability(
        key="training",
        available=True,
        state="degraded",
        eligible_for_production=False,
        reason=(
            "External training package export/import is available. Local execution requires "
            "CRYSTAL_TRAINING_PYTHON and CRYSTAL_TRAINING_WEIGHTS_DIR in the ai-batch worker."
        ),
    )


def evaluate_module_capabilities() -> tuple[CrystalModuleAvailability, ...]:
    """Return explicit capability states distinct from production eligibility."""
    return (
        CrystalModuleAvailability(
            key="stations",
            available=True,
            state="available",
            eligible_for_production=False,
            reason=(
                "Station configuration is active; production eligibility requires line sign-off."
            ),
        ),
        CrystalModuleAvailability(
            key="cameras",
            available=True,
            state="available",
            eligible_for_production=False,
            reason="Camera management is active; target hardware ingestion remains unvalidated.",
        ),
        CrystalModuleAvailability(
            key="recipes",
            available=True,
            state="available",
            eligible_for_production=False,
            reason="Versioned recipes are active; validate thresholds against held-out lots.",
        ),
        CrystalModuleAvailability(
            key="inspections",
            available=True,
            state="available",
            eligible_for_production=False,
            reason="Inspection orchestration is active; GPU/PLC target validation pending.",
        ),
        CrystalModuleAvailability(
            key="datasets",
            available=True,
            state="available",
            eligible_for_production=False,
            reason="Immutable dataset versioning is active.",
        ),
        _training_capability(),
        CrystalModuleAvailability(
            key="analytics",
            available=True,
            state="available",
            eligible_for_production=False,
            reason=(
                "Server-side operational yield analytics are active "
                "(excludes review/error/pending; first-pass yield is not modelled)."
            ),
        ),
    )


async def get_overview(
    db: AsyncSession,
    user_id: str,
) -> CrystalOverview:
    await authorize_crystal_operator(db, user_id)
    return CrystalOverview(modules=evaluate_module_capabilities())
