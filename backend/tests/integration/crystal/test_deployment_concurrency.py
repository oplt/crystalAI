"""Run against an explicitly supplied disposable PostgreSQL database."""

import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.recipes import service
from backend.modules.crystal.recipes.models import (
    CrystalDeployment,
    CrystalRecipe,
    CrystalRecipeVersion,
)
from backend.modules.crystal.stations.models import CrystalStation
from fastapi import HTTPException
from sqlalchemy import MetaData, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

INDEX = "uq_crystal_one_active_deployment_per_station"


@pytest_asyncio.fixture
async def database(monkeypatch):
    url = os.environ.get("CRYSTAL_DEPLOYMENT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set CRYSTAL_DEPLOYMENT_TEST_DATABASE_URL to a disposable PostgreSQL database")
    schema = f"deployment_test_{uuid4().hex}"
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    metadata = MetaData()
    for model in (
        CrystalStation,
        CrystalRecipe,
        CrystalModel,
        CrystalModelVersion,
        CrystalRecipeVersion,
        CrystalDeployment,
    ):
        model.__table__.to_metadata(metadata)
    async with engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.run_sync(metadata.create_all)
        await connection.execute(
            metadata.tables["crystal_models"]
            .insert()
            .values(
                id="logical-model", name="model", task_type="object_detection", created_by_id="user"
            )
        )
        await connection.execute(
            metadata.tables["crystal_model_versions"]
            .insert()
            .values(
                id="model",
                model_id="logical-model",
                version="1",
                format="onnx",
                storage_key="artifact.onnx",
                checksum="a" * 64,
                metadata_json={},
                status="approved",
                created_by_id="user",
            )
        )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(service, "AuditRepository", lambda _db: SimpleNamespace(log=AsyncMock()))
    async with sessions() as db:
        db.add(CrystalStation(id="station", name="station", created_by_id="user"))
        db.add(CrystalRecipe(id="recipe", name="recipe", created_by_id="user"))
        await db.flush()
        for number in range(3):
            db.add(
                CrystalRecipeVersion(
                    id=f"version-{number}",
                    recipe_id="recipe",
                    model_version_id="model",
                    version=str(number),
                    checksum="checksum",
                    status="published",
                    created_by_id="user",
                )
            )
        await db.commit()
    try:
        yield engine, sessions
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await engine.dispose()


async def activate(sessions, version):
    async with sessions() as db:
        return await service.activate_deployment(
            db,
            user_id="user",
            station_id="station",
            recipe_version_id=version,
        )


@pytest.mark.asyncio
async def test_two_simultaneous_activations_and_repeated_history(database, monkeypatch):
    _, sessions = database
    # Force both transactions to reach the station lock before either proceeds.
    lock_station = service._lock_station
    barrier = asyncio.Barrier(2)

    async def synchronized_lock(db, station_id):
        await asyncio.wait_for(barrier.wait(), timeout=10)
        await lock_station(db, station_id)

    monkeypatch.setattr(service, "_lock_station", synchronized_lock)
    results = await asyncio.wait_for(
        asyncio.gather(
            activate(sessions, "version-0"),
            activate(sessions, "version-1"),
        ),
        timeout=15,
    )
    assert len({result.id for result in results}) == 2
    monkeypatch.setattr(service, "_lock_station", lock_station)
    await activate(sessions, "version-2")
    async with sessions() as db:
        rows = list((await db.scalars(select(CrystalDeployment))).all())
        assert sum(row.status == "active" for row in rows) == 1
        assert sum(row.status == "inactive" for row in rows) == 2
        active = next(row for row in rows if row.status == "active")
        assert active.previous_recipe_version_id in {"version-0", "version-1"}


@pytest.mark.asyncio
async def test_simultaneous_rollbacks_have_one_winner(database):
    _, sessions = database
    await activate(sessions, "version-0")
    current = await activate(sessions, "version-1")

    async def rollback():
        async with sessions() as db:
            return await service.rollback_deployment(db, user_id="user", deployment_id=current.id)

    results = await asyncio.wait_for(
        asyncio.gather(rollback(), rollback(), return_exceptions=True), 15
    )
    assert sum(isinstance(result, CrystalDeployment) for result in results) == 1
    errors = [result for result in results if isinstance(result, HTTPException)]
    assert len(errors) == 1 and errors[0].status_code == 409
    async with sessions() as db:
        active = list(
            (
                await db.scalars(
                    select(CrystalDeployment).where(
                        CrystalDeployment.status == "active",
                    )
                )
            ).all()
        )
        assert len(active) == 1
        assert active[0].recipe_version_id == "version-0"


@pytest.mark.asyncio
async def test_index_blocks_writers_that_bypass_service(database):
    _, sessions = database
    await activate(sessions, "version-0")
    async with sessions() as db:
        db.add(
            CrystalDeployment(
                station_id="station", recipe_version_id="version-1", activated_by_id="user"
            )
        )
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["activate", "rollback"])
async def test_integrity_errors_return_409(database, monkeypatch, operation):
    _, sessions = database
    await activate(sessions, "version-0")
    current = await activate(sessions, "version-1")
    async with sessions() as db:
        monkeypatch.setattr(
            db,
            "commit",
            AsyncMock(
                side_effect=IntegrityError(
                    "conflict",
                    {},
                    RuntimeError("database details must not escape"),
                )
            ),
        )
        with pytest.raises(HTTPException) as error:
            if operation == "activate":
                await service.activate_deployment(
                    db, user_id="user", station_id="station", recipe_version_id="version-2"
                )
            else:
                await service.rollback_deployment(db, user_id="user", deployment_id=current.id)
        assert error.value.status_code == 409
        assert "database details" not in error.value.detail
    async with sessions() as db:
        assert (
            await db.scalar(
                select(func.count())
                .select_from(CrystalDeployment)
                .where(
                    CrystalDeployment.status == "active",
                )
            )
            == 1
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_constraint", [True, False])
async def test_migration_preserves_history_and_reconciles_ambiguity(database, legacy_constraint):
    engine, sessions = database
    path = (
        Path(__file__).parents[3] / "alembic/versions/a6c8d20f913b_active_deployment_uniqueness.py"
    )
    spec = importlib.util.spec_from_file_location("active_deployment_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    async with engine.begin() as connection:
        await connection.execute(text(f'DROP INDEX "{INDEX}"'))
        if legacy_constraint:
            await connection.execute(
                text(
                    "ALTER TABLE crystal_deployments ADD CONSTRAINT "
                    "uq_crystal_deployments_active_station UNIQUE (station_id, status)"
                )
            )
        for number in range(1 if legacy_constraint else 2):
            await connection.execute(
                CrystalDeployment.__table__.insert().values(
                    id=f"legacy-{number}",
                    station_id="station",
                    recipe_version_id="version-0",
                    activated_by_id="user",
                    status="active",
                )
            )

        def upgrade(sync_connection):
            migration.op = Operations(MigrationContext.configure(sync_connection))
            migration.upgrade()

        await connection.run_sync(upgrade)
    async with sessions() as db:
        rows = list((await db.scalars(select(CrystalDeployment))).all())
        assert len(rows) == (1 if legacy_constraint else 2)
        assert sum(row.status == "active" for row in rows) == 1
    await activate(sessions, "version-1")
    await activate(sessions, "version-2")


@pytest.mark.asyncio
async def test_repeated_rollback_preserves_history(database):
    _, sessions = database
    await activate(sessions, "version-0")
    current = await activate(sessions, "version-1")
    for _ in range(3):
        async with sessions() as db:
            current = await service.rollback_deployment(
                db, user_id="user", deployment_id=current.id
            )
    async with sessions() as db:
        rows = list((await db.scalars(select(CrystalDeployment))).all())
        assert sum(row.status == "active" for row in rows) == 1
        assert sum(row.status == "rolled_back" for row in rows) == 3
        assert len(rows) == 5


@pytest.mark.asyncio
async def test_activation_racing_rollback_keeps_one_active(database):
    _, sessions = database
    await activate(sessions, "version-0")
    current = await activate(sessions, "version-1")

    async def rollback():
        async with sessions() as db:
            return await service.rollback_deployment(db, user_id="user", deployment_id=current.id)

    results = await asyncio.wait_for(
        asyncio.gather(activate(sessions, "version-2"), rollback(), return_exceptions=True),
        15,
    )
    assert isinstance(results[0], CrystalDeployment)
    if isinstance(results[1], Exception):
        assert isinstance(results[1], HTTPException) and results[1].status_code == 409
    async with sessions() as db:
        active = list(
            (
                await db.scalars(
                    select(CrystalDeployment).where(
                        CrystalDeployment.status == "active",
                    )
                )
            ).all()
        )
        assert len(active) == 1
        assert active[0].recipe_version_id == "version-2"


@pytest.mark.asyncio
async def test_archived_model_rejects_activation_without_replacing_active_deployment(database):
    _, sessions = database
    await activate(sessions, "version-0")
    current = await activate(sessions, "version-1")
    async with sessions() as db:
        version = await db.get(CrystalModelVersion, "model")
        version.status = "archived"
        await db.commit()

    with pytest.raises(HTTPException) as error:
        await activate(sessions, "version-2")
    assert error.value.status_code == 409
    async with sessions() as db:
        active = list(
            (
                await db.scalars(
                    select(CrystalDeployment).where(CrystalDeployment.status == "active")
                )
            ).all()
        )
        assert len(active) == 1
        assert active[0].id == current.id


@pytest.mark.asyncio
async def test_rollback_revalidates_archived_dependency_and_preserves_current(database):
    _, sessions = database
    await activate(sessions, "version-0")
    current = await activate(sessions, "version-1")
    async with sessions() as db:
        version = await db.get(CrystalModelVersion, "model")
        version.status = "archived"
        await db.commit()

    async with sessions() as db:
        with pytest.raises(HTTPException) as error:
            await service.rollback_deployment(db, user_id="user", deployment_id=current.id)
    assert error.value.status_code == 409
    async with sessions() as db:
        active = list(
            (
                await db.scalars(
                    select(CrystalDeployment).where(CrystalDeployment.status == "active")
                )
            ).all()
        )
        assert len(active) == 1
        assert active[0].id == current.id


@pytest.mark.asyncio
async def test_rollback_rejects_unpublished_target_and_preserves_current(database):
    _, sessions = database
    await activate(sessions, "version-0")
    current = await activate(sessions, "version-1")
    async with sessions() as db:
        target = await db.get(CrystalRecipeVersion, "version-0")
        target.status = "draft"
        await db.commit()

    async with sessions() as db:
        with pytest.raises(HTTPException) as error:
            await service.rollback_deployment(db, user_id="user", deployment_id=current.id)
    assert error.value.status_code == 409
    async with sessions() as db:
        active = list(
            (
                await db.scalars(
                    select(CrystalDeployment).where(CrystalDeployment.status == "active")
                )
            ).all()
        )
        assert len(active) == 1
        assert active[0].id == current.id
