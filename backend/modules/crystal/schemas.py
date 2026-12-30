"""Request and response schemas for the crystal inspection domain."""

from typing import Literal

from pydantic import BaseModel, Field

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


class CrystalStatusResponse(BaseModel):
    status: Literal["available"]


class TrainingProviderCapabilityResponse(BaseModel):
    enabled: bool
    ready: bool
    reason: str
    supported_tasks: list[
        Literal["object_detection", "anomaly", "classification", "semantic_segmentation"]
    ]
    base_models: list[str] = Field(default_factory=list)
    devices: list[str] = Field(default_factory=list)


class CrystalModuleResponse(BaseModel):
    providers: dict[str, TrainingProviderCapabilityResponse] | None = None
    key: CrystalModuleKey
    available: bool
    state: CrystalCapabilityState = "available"
    eligible_for_production: bool = False
    reason: str | None = Field(default=None, max_length=500)


class CrystalOverviewResponse(BaseModel):
    modules: list[CrystalModuleResponse]
    role: Literal["owner", "editor", "viewer"]
