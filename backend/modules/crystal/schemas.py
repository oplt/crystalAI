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




class CrystalModuleResponse(BaseModel):
    key: CrystalModuleKey
    available: bool


class CrystalOverviewResponse(BaseModel):
    modules: list[CrystalModuleResponse]
