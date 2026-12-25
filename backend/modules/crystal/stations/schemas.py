from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class StationCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    location: str | None = Field(default=None, max_length=255)
    status: str = "active"
    config: dict[str, Any] = Field(default_factory=dict)


class StationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    location: str | None = Field(default=None, max_length=255)
    status: str | None = None
    config: dict[str, Any] | None = None


class StationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    description: str | None
    location: str | None
    status: str
    config_json: dict[str, Any] = Field(default_factory=dict)
    created_by_id: str
    created_at: datetime
    updated_at: datetime
