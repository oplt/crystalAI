"""Use-case orchestration and evidence-based capability evaluation for Crystal."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.training.readiness import ready_training_workers
from backend.modules.crystal.training.schemas import (
    APPROVED_BASE_MODELS,
    APPROVED_DEVICES,
)

CrystalModuleKey = Literal[
    "stations",
    "cameras",
    "recipes",
    "inspections",
    "datasets",
    "training",
    "analytics",
    "robotics",
]
CrystalCapabilityState = Literal["available", "degraded", "disabled", "unvalidated"]


@dataclass(frozen=True, slots=True)
class TrainingProviderCapability:
    enabled: bool
    ready: bool
    reason: str
    supported_tasks: tuple[str, ...] = ("object_detection",)
    base_models: tuple[str, ...] = ()
    devices: tuple[str, ...] = ()


def training_provider_capabilities() -> dict[str, TrainingProviderCapability]:
    workers = ready_training_workers()
    local_ready = bool(workers)
    kaggle_ready = bool(
        shutil.which("kaggle")
        and getattr(settings, "KAGGLE_API_TOKEN", "")
        and getattr(settings, "CRYSTAL_KAGGLE_USERNAME", "")
    )
    all_tasks = ("object_detection", "anomaly", "classification", "semantic_segmentation")
    return {
        "local": TrainingProviderCapability(
            supported_tasks=all_tasks,
            enabled=True,
            ready=local_ready,
            base_models=tuple(
                sorted({model for worker in workers for model in worker["base_models"]})
            ),
            devices=tuple(sorted({device for worker in workers for device in worker["devices"]})),
            reason=(
                "Local isolated trainer is ready on a healthy ai-batch worker."
                if local_ready
                else "Local training starts a dedicated ai-batch worker on demand "
                "when the job is created."
            ),
        ),
        "external": TrainingProviderCapability(
            enabled=True,
            ready=True,
            reason="External package export/import is available; jobs wait for ONNX import.",
            base_models=tuple(sorted(APPROVED_BASE_MODELS)),
            devices=tuple(sorted(APPROVED_DEVICES)),
            supported_tasks=all_tasks,
        ),
        "kaggle": TrainingProviderCapability(
            enabled=True,
            ready=kaggle_ready,
            reason=(
                "Kaggle CLI and credentials are available for private CPU training."
                if kaggle_ready
                else (
                    "Install and authenticate the Kaggle CLI, then configure the Kaggle "
                    "username and API token."
                )
            ),
            base_models=tuple(sorted(APPROVED_BASE_MODELS)),
            devices=("cpu",),
            supported_tasks=all_tasks,
        ),
        "colab": TrainingProviderCapability(
            enabled=True,
            ready=True,
            reason="Colab remote training generates a CPU notebook; import the result back here.",
            base_models=tuple(sorted(APPROVED_BASE_MODELS)),
            devices=("cpu",),
            supported_tasks=all_tasks,
        ),
    }


@dataclass(frozen=True, slots=True)
class CrystalModuleAvailability:
    key: CrystalModuleKey
    available: bool
    state: CrystalCapabilityState
    eligible_for_production: bool
    reason: str | None = None
    providers: dict[str, TrainingProviderCapability] | None = None


@dataclass(frozen=True, slots=True)
class CrystalOverview:
    modules: tuple[CrystalModuleAvailability, ...]
    role: Literal["owner", "editor", "viewer"]


def _training_capability() -> CrystalModuleAvailability:
    providers = training_provider_capabilities()
    if providers["local"].ready:
        return CrystalModuleAvailability(
            key="training",
            providers=providers,
            available=True,
            state="available",
            eligible_for_production=False,
            reason="Local isolated training and external package export/import are available.",
        )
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
            providers=providers,
            available=True,
            state="unvalidated",
            eligible_for_production=False,
            reason=(
                "Trainer interpreter and weights exist on the API host, but ai-batch worker "
                "installation and execution have not been verified. External package "
                "export/import is available."
            ),
        )
    return CrystalModuleAvailability(
        key="training",
        providers=providers,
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
        CrystalModuleAvailability(
            key="robotics",
            available=True,
            state="unvalidated",
            eligible_for_production=False,
            reason=(
                "Robotics routes and simulation persistence are available; physical picking "
                "and localization remain unvalidated for production."
            ),
        ),
    )


async def get_overview(
    db: AsyncSession,
    user_id: str,
) -> CrystalOverview:
    member = await authorize_crystal_operator(db, user_id)
    return CrystalOverview(
        modules=evaluate_module_capabilities(),
        role=cast(Literal["owner", "editor", "viewer"], member.role),
    )
