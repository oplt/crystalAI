"""Disposable PostgreSQL and storage fixtures for camera control-plane tests."""

import asyncio
import os
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.modules.crystal.analytics.models import CrystalTrackingEvent
from backend.modules.crystal.calibration.models import CrystalCalibration
from backend.modules.crystal.cameras.models import CrystalCamera, CrystalCameraEvent
from backend.modules.crystal.cameras.service import hash_runtime_token
from backend.modules.crystal.inspections.models import CrystalInspection, CrystalInspectionResult
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
)
from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.models import CrystalWorkspaceMember
from backend.modules.crystal.recipes.models import (
    CrystalDeployment,
    CrystalRecipe,
    CrystalRecipeVersion,
)
from backend.modules.crystal.robotics.models import (
    CrystalRoboticsConfiguration,
    CrystalRoboticsJob,
    CrystalRoboticsResult,
)
from backend.modules.crystal.stations.models import CrystalStation
from backend.modules.identity.models import User
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

JPEG = Path(__file__).resolve().parents[4] / "tests/fixtures/crystal/camera_v1/frame.jpg"


class CameraStorage:
    def __init__(self):
        self.objects = {}
        self.deleted = []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()

    async def put_bytes(self, key, content, **_kwargs):
        self.entered.set()
        await self.release.wait()
        self.objects[key] = content

    async def get_bytes(self, key):
        return self.objects[key]

    async def delete_object(self, key):
        self.deleted.append(key)
        self.objects.pop(key, None)


@pytest.fixture
def camera_storage():
    return CameraStorage()


@pytest_asyncio.fixture
async def camera_database():
    url = os.environ.get("CRYSTAL_CAMERA_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set CRYSTAL_CAMERA_TEST_DATABASE_URL to disposable PostgreSQL")
    schema = f"camera_test_{uuid4().hex}"
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    metadata = MetaData()
    for model in (
        User,
        CrystalWorkspaceMember,
        CrystalStation,
        CrystalCamera,
        CrystalCameraEvent,
        CrystalTrackingEvent,
        CrystalCalibration,
        CrystalRoboticsConfiguration,
        CrystalRoboticsJob,
        CrystalRoboticsResult,
        CrystalModel,
        CrystalModelVersion,
        CrystalRecipe,
        CrystalRecipeVersion,
        CrystalDeployment,
        CrystalInspection,
        CrystalInspectionResult,
        CrystalIndustrialIntegration,
        CrystalIndustrialTrigger,
        CrystalIndustrialDelivery,
    ):
        model.__table__.to_metadata(metadata)
    async with engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.run_sync(metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        db.add(User(id="user", email="camera@example.test", password_hash="test-only"))  # noqa: S106
        await db.flush()
        db.add(CrystalWorkspaceMember(user_id="user", role="owner"))
        db.add(CrystalStation(id="station", name="fixture", created_by_id="user"))
        db.add(CrystalModel(id="model", name="fixture", created_by_id="user"))
        db.add(CrystalRecipe(id="recipe", name="fixture", status="published", created_by_id="user"))
        await db.flush()
        db.add(
            CrystalModelVersion(
                id="model-version",
                model_id="model",
                version="v1",
                storage_key="artifact",
                checksum="a" * 64,
                status="approved",
                created_by_id="user",
            )
        )
        await db.flush()
        db.add(
            CrystalRecipeVersion(
                id="recipe-version",
                recipe_id="recipe",
                model_version_id="model-version",
                version="v1",
                status="published",
                checksum="b" * 64,
                created_by_id="user",
            )
        )
        await db.flush()
        db.add(
            CrystalDeployment(
                id="deployment",
                station_id="station",
                recipe_version_id="recipe-version",
                activated_by_id="user",
            )
        )
        db.add(
            CrystalCamera(
                id="camera",
                station_id="station",
                name="fixture",
                source_type="usb",
                source_config_json={"device": 0},
                token_hash=hash_runtime_token("runtime-token"),
                status="offline",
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
