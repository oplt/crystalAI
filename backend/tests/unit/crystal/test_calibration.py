"""Calibration registry contract tests."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.calibration import schemas, service
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.router import router as crystal_router
from backend.modules.crystal.stations.models import CrystalStation
from fastapi import HTTPException
from pydantic import ValidationError


def test_calibration_package_is_available() -> None:
    assert importlib.util.find_spec("backend.modules.crystal.calibration") is not None


def _geometry() -> dict:
    return {
        "focal_length_mm": 50.0,
        "pixel_size_mm": 0.005,
        "working_distance_mm": 1000.0,
        "principal_point_px": [320.0, 240.0],
        "distortion_coefficients": [0.0, 0.0, 0.0, 0.0],
        "image_width_px": 640,
        "image_height_px": 480,
    }


def _uncertainty() -> dict:
    return {
        "scale_factor": 0.01,
        "translation_mm": 0.5,
        "angular_deg": 0.1,
        "coverage_probability": 0.95,
    }


def _payload() -> dict:
    return {
        "version": "cal-2026-001",
        "station_id": "station-1",
        "camera_id": "camera-1",
        "lens_id": "lens-1",
        "geometry": _geometry(),
        "uncertainty": _uncertainty(),
    }


def test_geometry_and_uncertainty_are_validated() -> None:

    geometry = schemas.CalibrationGeometry(**_geometry())
    uncertainty = schemas.CalibrationUncertainty(**_uncertainty())
    assert geometry.image_width_px == 640
    assert uncertainty.coverage_probability == 0.95

    invalid_geometry = _geometry()
    invalid_geometry["focal_length_mm"] = 0
    with pytest.raises(ValidationError):
        schemas.CalibrationGeometry(**invalid_geometry)

    invalid_uncertainty = _uncertainty()
    invalid_uncertainty["scale_factor"] = -0.1
    with pytest.raises(ValidationError):
        schemas.CalibrationUncertainty(**invalid_uncertainty)


def test_calibration_payload_and_checksum_are_versioned() -> None:

    payload = schemas.CalibrationCreate(**_payload())
    assert payload.version == "cal-2026-001"
    first = schemas.calibration_checksum(payload.model_dump(mode="json"))
    assert first == schemas.calibration_checksum(payload.model_dump(mode="json"))

    changed = _payload()
    changed["version"] = "cal-2026-002"
    assert first != schemas.calibration_checksum(changed)


def test_calibration_checksum_ignores_only_the_checksum_field() -> None:

    payload = _payload()
    payload["checksum"] = "client-value"
    without_checksum = _payload()
    assert schemas.calibration_checksum(payload) == schemas.calibration_checksum(without_checksum)
    without_checksum["notes"] = "different"
    assert schemas.calibration_checksum(payload) != schemas.calibration_checksum(without_checksum)


@pytest.mark.asyncio
async def test_create_calibration_rejects_camera_from_another_station(monkeypatch) -> None:

    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())

    async def fake_workspace_get(_db, model, identity):
        if model is CrystalStation:
            return SimpleNamespace(id=identity)
        if model is CrystalCamera:
            return SimpleNamespace(id=identity, station_id="station-2")
        return None

    monkeypatch.setattr(service, "workspace_get", fake_workspace_get)
    payload = schemas.CalibrationCreate(**_payload())
    with pytest.raises(HTTPException) as exc_info:
        await service.create_calibration(AsyncMock(), user_id="user-1", payload=payload)
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_create_calibration_computes_checksum_and_requires_editor(monkeypatch) -> None:

    authorize = AsyncMock()
    monkeypatch.setattr(service, "authorize_crystal_operator", authorize)

    async def fake_workspace_get(_db, model, identity):
        if model is CrystalStation:
            return SimpleNamespace(id=identity)
        if model is CrystalCamera:
            return SimpleNamespace(id=identity, station_id="station-1")
        return None

    monkeypatch.setattr(service, "workspace_get", fake_workspace_get)
    created = SimpleNamespace(id="calibration-1")
    create_repository = AsyncMock(return_value=created)
    monkeypatch.setattr(service.repository, "create_calibration", create_repository)
    monkeypatch.setattr(service.repository, "find_version", AsyncMock(return_value=None))
    db = AsyncMock()
    payload = schemas.CalibrationCreate(**_payload())

    assert await service.create_calibration(db, user_id="user-1", payload=payload) is created
    authorize.assert_awaited_once_with(db, "user-1", editor=True)
    assert create_repository.await_args.kwargs["checksum"] == schemas.calibration_checksum(
        payload.model_dump(mode="json")
    )
    assert create_repository.await_args.kwargs["status"] == "uploaded"
    db.commit.assert_awaited_once()


def _stored_entity() -> SimpleNamespace:

    payload = _payload()
    content = schemas.CalibrationCreate(**payload).model_dump(mode="json")
    return SimpleNamespace(
        id="calibration-1",
        version=payload["version"],
        station_id=payload["station_id"],
        camera_id=payload["camera_id"],
        lens_id=payload["lens_id"],
        geometry_json=payload["geometry"],
        uncertainty_json=payload["uncertainty"],
        notes=None,
        approval_notes=None,
        status="uploaded",
        checksum=schemas.calibration_checksum(content),
        created_by_id="user-1",
        approved_by_id=None,
        approved_at=None,
    )


@pytest.mark.asyncio
async def test_review_preserves_content_and_records_approver(monkeypatch) -> None:

    entity = _stored_entity()
    original_checksum = entity.checksum
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service.repository, "get_calibration", AsyncMock(return_value=entity))

    async def update(_db, current, **values):
        for key, value in values.items():
            setattr(current, key, value)
        return current

    monkeypatch.setattr(service.repository, "update_calibration_status", update)
    db = AsyncMock()
    result = await service.review_calibration(
        db,
        user_id="approver-1",
        calibration_id=entity.id,
        payload=schemas.CalibrationApproval(status="approved", notes="reviewed"),
    )
    assert result.status == "approved"
    assert result.approved_by_id == "approver-1"
    assert result.approval_notes == "reviewed"
    assert result.notes is None
    assert result.checksum == original_checksum


@pytest.mark.asyncio
async def test_tampered_calibration_cannot_be_used(monkeypatch) -> None:

    entity = _stored_entity()
    entity.geometry_json["focal_length_mm"] = 999
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service.repository, "get_calibration", AsyncMock(return_value=entity))
    with pytest.raises(HTTPException) as exc_info:
        await service.get_approved_calibration(
            AsyncMock(), user_id="user-1", calibration_id=entity.id
        )
    assert exc_info.value.status_code == 409


def test_calibration_routes_are_registered() -> None:
    paths = {route.path for route in crystal_router.routes}
    assert "/calibrations" in paths
    assert "/calibrations/{calibration_id}" in paths
    assert "/calibrations/{calibration_id}/review" in paths


def test_calibration_schema_contract_is_present() -> None:
    table = __import__(
        "backend.modules.crystal.calibration.models",
        fromlist=["CrystalCalibration"],
    ).CrystalCalibration.__table__
    assert {column.name for column in table.columns} >= {
        "id",
        "station_id",
        "camera_id",
        "lens_id",
        "version",
        "geometry_json",
        "uncertainty_json",
        "status",
        "checksum",
        "notes",
        "approval_notes",
    }
    index_names = {index.name for index in table.indexes}
    assert "ix_crystal_calibrations_station_camera" in index_names
    assert "ix_crystal_calibrations_status" in index_names
    assert "uq_crystal_calibrations_scope_version" in index_names


def test_runtime_gold_calibration_checksum_matches_backend_contract() -> None:
    fixture = (
        Path(__file__).resolve().parents[4]
        / "services/crystal-runtime/tests/fixtures/measurement_v1/calibration.json"
    )
    payload = json.loads(fixture.read_text())
    content = {
        key: payload[key]
        for key in (
            "version",
            "station_id",
            "camera_id",
            "lens_id",
            "geometry",
            "uncertainty",
            "notes",
        )
    }
    assert schemas.calibration_checksum(content) == payload["checksum"]
