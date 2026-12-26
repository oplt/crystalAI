"""Runtime artifact/calibration delivery scope and route contracts."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.cameras import service as camera_service_module
from backend.modules.crystal.cameras.router import router
from backend.modules.crystal.cameras.service import CameraService
from fastapi import HTTPException


def _context() -> SimpleNamespace:
    return SimpleNamespace(
        model_version=SimpleNamespace(id="primary-version"),
        recipe_version=SimpleNamespace(
            stages_json=[
                {
                    "provider": "anomaly",
                    "artifacts": [{"model_version_id": "artifact-version"}],
                    "calibration": {"calibration_version_id": "calibration-1"},
                }
            ]
        ),
    )


@pytest.mark.asyncio
async def test_runtime_artifact_is_limited_to_active_recipe(monkeypatch) -> None:
    service = CameraService(AsyncMock())
    monkeypatch.setattr(service, "_active_recipe", AsyncMock(return_value=_context()))
    version = SimpleNamespace(id="artifact-version", storage_key="artifact-key", checksum="abc")
    load_model = AsyncMock(return_value=(version, SimpleNamespace(id="model")))
    monkeypatch.setattr(service, "_load_model", load_model)
    monkeypatch.setattr(
        camera_service_module, "load_model_artifact", AsyncMock(return_value=b"artifact")
    )
    camera = SimpleNamespace(station_id="station")

    loaded, content = await service.get_runtime_artifact(camera, "artifact-version")
    assert loaded is version
    assert content == b"artifact"
    load_model.assert_awaited_once_with("artifact-version", required=True)
    with pytest.raises(HTTPException) as error:
        await service.get_runtime_artifact(camera, "unrelated-version")
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_runtime_calibration_requires_active_recipe_reference(monkeypatch) -> None:
    service = CameraService(AsyncMock())
    monkeypatch.setattr(service, "_active_recipe", AsyncMock(return_value=_context()))
    entity = SimpleNamespace(id="calibration-1")
    get_record = AsyncMock(return_value=entity)
    monkeypatch.setattr(
        camera_service_module.calibration_service,
        "get_approved_calibration_record",
        get_record,
    )
    camera = SimpleNamespace(station_id="station")

    assert await service.get_runtime_calibration(camera, "calibration-1") is entity
    get_record.assert_awaited_once_with(service.db, calibration_id="calibration-1")
    with pytest.raises(HTTPException) as error:
        await service.get_runtime_calibration(camera, "unrelated-calibration")
    assert error.value.status_code == 403


def test_runtime_delivery_routes_are_registered() -> None:
    paths = {route.path for route in router.routes}
    assert "/cameras/runtime/artifacts/{model_version_id}" in paths
    assert "/cameras/runtime/calibrations/{calibration_id}" in paths
