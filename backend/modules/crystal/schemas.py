"""Request and response schemas for the crystal inspection domain."""

from typing import Literal

from pydantic import BaseModel

CrystalModuleKey = Literal[
    "stations",
    "cameras",
    "recipes",
    "inspections",
    "datasets",
    "training",
    "analytics",
]


class CrystalStatusResponse(BaseModel):
    status: Literal["available"]


class CrystalProjectResponse(BaseModel):
    id: str
    name: str


class CrystalModuleResponse(BaseModel):
    key: CrystalModuleKey
    available: bool


class CrystalOverviewResponse(BaseModel):
    project: CrystalProjectResponse | None
    projects: list[CrystalProjectResponse]
    accessible_project_count: int
    modules: list[CrystalModuleResponse]
