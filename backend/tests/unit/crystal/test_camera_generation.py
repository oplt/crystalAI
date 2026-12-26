"""Deployment generation and runtime health contract regressions."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.cameras.schemas import RuntimeHealthMetrics
from backend.modules.crystal.cameras.service import CameraService, runtime_deployment_generation


def _context(activated_at: datetime):
    return (
        SimpleNamespace(id="deployment-1", activated_at=activated_at),
        SimpleNamespace(id="recipe-version-1", checksum="recipe-checksum"),
        SimpleNamespace(id="model-version-1", checksum="a" * 64),
    )


def test_generation_is_stable_and_changes_with_activation() -> None:
    activated = datetime(2026, 1, 1, tzinfo=UTC)
    first = runtime_deployment_generation(*_context(activated))
    assert first == runtime_deployment_generation(*_context(activated))
    assert len(first) == 64
    assert first != runtime_deployment_generation(*_context(datetime(2026, 1, 2, tzinfo=UTC)))


def test_health_accepts_desired_and_applied_generations() -> None:
    metrics = RuntimeHealthMetrics(
        frames_acquired=0,
        frames_inferred=0,
        frames_dropped=0,
        missed_triggers=0,
        trigger_timeouts=0,
        fps=0,
        status="running",
        desired_deployment_generation="desired-2",
        applied_deployment_generation="applied-1",
    )
    assert metrics.desired_deployment_generation == "desired-2"
    assert metrics.applied_deployment_generation == "applied-1"


@pytest.mark.asyncio
async def test_recipe_response_contains_generation_and_model_checksum(monkeypatch) -> None:
    deployment, recipe_version, model_version = _context(datetime.now(UTC))
    context = SimpleNamespace(
        station=SimpleNamespace(id="station-1"),
        deployment=deployment,
        recipe=SimpleNamespace(id="recipe-1"),
        recipe_version=SimpleNamespace(
            **vars(recipe_version),
            version="1",
            rules_json=[],
            preprocessing_json={},
            regions_of_interest_json=[],
            timeout_settings_json={},
            evidence_retention_json={},
            stages_json=[],
        ),
        model_version=SimpleNamespace(**vars(model_version), version="v1", metadata_json={}),
        model=SimpleNamespace(id="model-1"),
    )
    service = CameraService(AsyncMock())
    monkeypatch.setattr(service, "_active_recipe", AsyncMock(return_value=context))

    response = await service.get_recipe(SimpleNamespace(id="camera-1"))

    assert response.deployment_generation == runtime_deployment_generation(
        deployment, context.recipe_version, context.model_version
    )
    assert response.model_checksum == "a" * 64
