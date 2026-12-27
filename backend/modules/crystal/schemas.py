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


class CrystalModuleResponse(BaseModel):
    key: CrystalModuleKey
    available: bool
    state: CrystalCapabilityState = "available"
    eligible_for_production: bool = False
    reason: str | None = Field(default=None, max_length=500)


class CrystalOverviewResponse(BaseModel):
    modules: list[CrystalModuleResponse]
    role: Literal["owner", "editor", "viewer"]
