"""Unavailable vision adapters must never enter production recipes or deployments."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.recipes import service
from backend.modules.crystal.recipes.schemas import RecipeVersionCreate
from fastapi import HTTPException
from pydantic import ValidationError

PROVIDERS = ["anomaly", "segmentation", "measurement", "ocr"]


@pytest.mark.parametrize("provider", PROVIDERS)
def test_recipe_api_schema_rejects_placeholder(provider):
    with pytest.raises(ValidationError, match="not available"):
        RecipeVersionCreate(version="1", model_version_id="model", stages=[{"provider": provider}])


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("operation", ["activate", "rollback", "publish"])
async def test_stored_placeholder_recipe_cannot_be_enabled(provider, operation, monkeypatch):
    version = SimpleNamespace(
        status="published", stages_json=[{"provider": provider}], recipe_id="recipe"
    )
    deployment = SimpleNamespace(
        status="active", station_id="station", previous_recipe_version_id="previous"
    )
    db = AsyncMock()
    db.scalar.side_effect = [deployment, version] if operation == "rollback" else [version]
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "_lock_station", AsyncMock())
    monkeypatch.setattr(service, "get_recipe", AsyncMock())
    with pytest.raises(HTTPException, match="not available") as error:
        if operation == "activate":
            await service.activate_deployment(
                db, user_id="user", station_id="station", recipe_version_id="version"
            )
        elif operation == "rollback":
            await service.rollback_deployment(db, user_id="user", deployment_id="deployment")
        else:
            await service.publish_version(db, user_id="user", version_id="version")
    assert error.value.status_code == 409
    db.flush.assert_not_awaited()
    db.commit.assert_not_awaited()
