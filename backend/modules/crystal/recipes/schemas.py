from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.modules.crystal.inspections.schemas import InspectionRuleSchema

MAX_TIMEOUT_MS = 300_000


UNAVAILABLE_PROVIDERS = frozenset({"anomaly", "segmentation", "measurement", "ocr"})


def validate_available_stages(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for stage in stages:
        if stage.get("provider") in UNAVAILABLE_PROVIDERS:
            raise ValueError("Advanced vision provider not available for production inspection.")
    return stages


class RecipeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)


class RecipeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    status: str | None = None


class RecipeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None
    status: str
    created_by_id: str
    created_at: datetime
    updated_at: datetime


class RecipeVersionCreate(BaseModel):
    version: str = Field(min_length=1, max_length=64)
    model_version_id: str = Field(min_length=1, max_length=36)
    preprocessing: dict[str, Any] = Field(default_factory=dict)
    regions_of_interest: list[dict[str, Any]] = Field(default_factory=list)
    rules: list[InspectionRuleSchema] = Field(default_factory=list)
    timeout_settings: dict[str, Any] = Field(default_factory=dict)
    evidence_retention: dict[str, Any] = Field(default_factory=dict)
    stages: list[dict[str, Any]] = Field(default_factory=list, max_length=20)

    @field_validator("stages")
    @classmethod
    def available_stages(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return validate_available_stages(value)

    @field_validator("timeout_settings")
    @classmethod
    def timeout_bounds(cls, value: dict[str, Any]) -> dict[str, Any]:
        timeout_ms = value.get("timeout_ms")
        if timeout_ms is not None and (
            not isinstance(timeout_ms, (int, float))
            or timeout_ms <= 0
            or timeout_ms > MAX_TIMEOUT_MS
        ):
            raise ValueError("timeout_ms must be greater than zero and at most 300000.")
        return value


class RecipeVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    recipe_id: str
    version: str
    model_version_id: str
    preprocessing_json: dict[str, Any]
    stages_json: list[dict[str, Any]] = Field(default_factory=list)
    regions_of_interest_json: list[dict[str, Any]]
    rules_json: list[dict[str, Any]]
    timeout_settings_json: dict[str, Any]
    evidence_retention_json: dict[str, Any]
    status: str
    checksum: str
    created_by_id: str
    published_by_id: str | None
    created_at: datetime
    published_at: datetime | None


class DeploymentCreate(BaseModel):
    station_id: str = Field(min_length=1, max_length=36)
    recipe_version_id: str = Field(min_length=1, max_length=36)


class DeploymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    station_id: str
    recipe_version_id: str
    previous_recipe_version_id: str | None
    status: str
    activated_by_id: str
    activated_at: datetime
    rolled_back_at: datetime | None
