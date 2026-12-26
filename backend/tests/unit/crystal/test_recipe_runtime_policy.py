from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.recipes.eligibility import validate_recipe_eligibility
from backend.modules.crystal.recipes.schemas import validate_recipe_runtime_policy
from fastapi import HTTPException


def test_empty_recipe_runtime_policies_remain_supported() -> None:
    validate_recipe_runtime_policy(regions=[], timeout_settings={}, evidence_retention={})


@pytest.mark.parametrize(
    "overrides",
    [
        {"regions": [{"x": 0, "y": 0, "width": 10, "height": 10}]},
        {"timeout_settings": {"timeout_ms": 1000}},
        {"evidence_retention": {"days": 7}},
    ],
)
def test_unsupported_recipe_runtime_policies_are_rejected(overrides) -> None:
    values = {
        "regions": [],
        "timeout_settings": {},
        "evidence_retention": {},
        **overrides,
    }
    with pytest.raises(ValueError, match="not implemented"):
        validate_recipe_runtime_policy(**values)


@pytest.mark.asyncio
async def test_eligibility_rejects_unsupported_roi_before_dependency_loading() -> None:
    version = SimpleNamespace(
        regions_of_interest_json=[{"x": 0, "y": 0, "width": 10, "height": 10}],
        timeout_settings_json={},
        evidence_retention_json={},
    )

    with pytest.raises(HTTPException) as error:
        await validate_recipe_eligibility(AsyncMock(), version)

    assert error.value.status_code == 409
    assert "not implemented" in error.value.detail
