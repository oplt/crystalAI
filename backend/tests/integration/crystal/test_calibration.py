"""Calibration registry persistence against disposable PostgreSQL."""

import os
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.modules.crystal.calibration import schemas, service
from backend.modules.crystal.calibration.models import CrystalCalibration
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.models import CrystalWorkspaceMember
from backend.modules.crystal.stations.models import CrystalStation
from backend.modules.identity.models import User
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest_asyncio.fixture
async def calibration_database():
    url = os.environ.get("CRYSTAL_CALIBRATION_TEST_DATABASE_URL") or os.environ.get(
        "CRYSTAL_ACCURACY_TEST_DATABASE_URL"
    )
    if not url:
        pytest.skip("Set CRYSTAL_CALIBRATION_TEST_DATABASE_URL to disposable PostgreSQL")
    schema = f"calibration_test_{uuid4().hex}"
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    metadata = MetaData()
    for model in (
        User,
        CrystalWorkspaceMember,
        CrystalStation,
        CrystalCamera,
        CrystalCalibration,
    ):
        model.__table__.to_metadata(metadata)
    async with engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.run_sync(metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        db.add(User(id="user", email="calibration@example.test", password_hash="test-only"))  # noqa: S106
        await db.flush()
        db.add(CrystalWorkspaceMember(user_id="user", role="owner"))
        db.add(CrystalStation(id="station", name="fixture", created_by_id="user"))
        await db.flush()
        db.add(
            CrystalCamera(
                id="camera",
                station_id="station",
                name="fixture",
                source_type="usb",
                source_config_json={"device": 0},
                created_by_id="user",
            )
        )
        await db.commit()
    try:
        yield sessions
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await engine.dispose()


def _payload() -> schemas.CalibrationCreate:
    return schemas.CalibrationCreate(
        version="calibration-v1",
        station_id="station",
        camera_id="camera",
        lens_id="lens-50mm",
        geometry={
            "focal_length_mm": 50.0,
            "pixel_size_mm": 0.005,
            "working_distance_mm": 1000.0,
            "principal_point_px": [320.0, 240.0],
            "distortion_coefficients": [0.0, 0.0, 0.0, 0.0],
            "image_width_px": 640,
            "image_height_px": 480,
        },
        uncertainty={
            "scale_factor": 0.01,
            "translation_mm": 0.5,
            "angular_deg": 0.1,
            "coverage_probability": 0.95,
        },
        notes="fixture calibration",
    )


@pytest.mark.asyncio
async def test_approved_calibration_persists_with_immutable_lineage(calibration_database):
    payload = _payload()
    async with calibration_database() as db:
        created = await service.create_calibration(db, user_id="user", payload=payload)
        assert created.status == "uploaded"
        assert created.checksum == schemas.calibration_checksum(payload.model_dump(mode="json"))
        reviewed = await service.review_calibration(
            db,
            user_id="user",
            calibration_id=created.id,
            payload=schemas.CalibrationApproval(status="approved", notes="gold reviewed"),
        )
        assert reviewed.status == "approved"
        assert reviewed.approval_notes == "gold reviewed"
        resolved = await service.get_approved_calibration(
            db, user_id="user", calibration_id=created.id
        )
        assert resolved.geometry["focal_length_mm"] == 50.0
        assert resolved.uncertainty["coverage_probability"] == 0.95

    async with calibration_database() as db:
        stored = await db.get(CrystalCalibration, created.id)
        assert stored is not None
        assert stored.station_id == "station"
        assert stored.camera_id == "camera"
        assert stored.lens_id == "lens-50mm"
        assert stored.notes == "fixture calibration"
        assert stored.approval_notes == "gold reviewed"
        assert stored.approved_by_id == "user"
        assert stored.checksum == created.checksum
        assert schemas.CalibrationRead.model_validate(stored).checksum == created.checksum
