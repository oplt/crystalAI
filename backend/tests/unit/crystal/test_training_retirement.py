"""Database checks for disabled training and duplicate legacy deliveries."""

import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from backend.modules.crystal.datasets.models import CrystalDatasetVersion
from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.training import service
from backend.modules.crystal.training.models import CrystalTrainingJob
from fastapi import HTTPException
from sqlalchemy import Column, MetaData, String, Table, create_engine
from sqlalchemy.orm import Session


class AsyncSessionAdapter:
    def __init__(self, session):
        self.session = session

    async def execute(self, statement):
        return await asyncio.to_thread(self.session.execute, statement)

    async def commit(self):
        await asyncio.to_thread(self.session.commit)

    async def refresh(self, entity):
        await asyncio.to_thread(self.session.refresh, entity)


@pytest.fixture
def engine(tmp_path):
    database = create_engine(f"sqlite:///{tmp_path / 'training.db'}")
    metadata = MetaData()
    for model in (CrystalDatasetVersion, CrystalModel, CrystalModelVersion):
        Table(model.__tablename__, metadata, Column("id", String, primary_key=True))
    CrystalTrainingJob.__table__.to_metadata(metadata)
    metadata.create_all(database)
    yield database
    database.dispose()


def insert_job(engine, status="queued", cancel_requested=False):
    with Session(engine) as db:
        db.add(
            CrystalTrainingJob(
                id="job",
                dataset_version_id="dataset",
                name="legacy",
                provider="local",
                created_by_id="user",
                status=status,
                cancel_requested=cancel_requested,
            )
        )
        db.commit()


@pytest.mark.asyncio
async def test_concurrent_deliveries_retire_only_once(engine):
    insert_job(engine)
    with Session(engine) as first, Session(engine) as second:
        results = await asyncio.gather(
            service.execute_job(AsyncSessionAdapter(first), job_id="job"),
            service.execute_job(AsyncSessionAdapter(second), job_id="job"),
        )
        assert sum(result is not None for result in results) == 1
    with Session(engine) as db:
        job = db.get(CrystalTrainingJob, "job")
        assert job.status == "failed"
        assert job.progress == 0
        assert job.completed_at is not None
        assert job.error_message == "Training is disabled; no trainer was executed."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,cancel_requested,expected",
    [
        ("running", False, "failed"),
        ("running", True, "cancelled"),
        ("cancelled", True, "cancelled"),
        ("completed", False, "completed"),
        ("failed", False, "failed"),
    ],
)
async def test_legacy_recovery_preserves_terminal_states(
    engine, status, cancel_requested, expected
):
    insert_job(engine, status, cancel_requested)
    with Session(engine) as db:
        await service.execute_job(AsyncSessionAdapter(db), job_id="job")
    with Session(engine) as db:
        assert db.get(CrystalTrainingJob, "job").status == expected


@pytest.mark.asyncio
async def test_fresh_database_cancellation_overrides_stale_loaded_job(engine):
    insert_job(engine, "running")
    with Session(engine) as stale:
        job = stale.get(CrystalTrainingJob, "job")
        stale.commit()
        with Session(engine) as other:
            other.get(CrystalTrainingJob, "job").cancel_requested = True
            other.commit()
        await service.execute_job(AsyncSessionAdapter(stale), job_id="job")
        assert job.status == "cancelled"
        assert job.error_message is None


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["local", "external"])
async def test_retries_with_unavailable_broker_never_persist_or_publish(provider, monkeypatch):
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    publish = Mock(side_effect=RuntimeError("broker secret must never escape"))
    monkeypatch.setattr("backend.workers.tasks.run_crystal_training_task.apply_async", publish)
    db = Mock()
    for _ in range(2):
        with pytest.raises(HTTPException) as error:
            await service.create_job(
                db,
                user_id="user",
                dataset_version_id="version",
                model_id=None,
                name="job",
                provider=provider,
                config={},
            )
        assert error.value.status_code == 501
        assert "secret" not in error.value.detail
    assert db.mock_calls == []
    publish.assert_not_called()


@pytest.mark.parametrize(
    "status,cancel_requested,expected",
    [
        ("queued", False, "failed"),
        ("running", False, "failed"),
        ("running", True, "cancelled"),
        ("completed", False, "completed"),
    ],
)
def test_migration_retires_orphaned_rows_without_broker(
    engine, monkeypatch, status, cancel_requested, expected
):
    insert_job(engine, status, cancel_requested)
    path = (
        Path(__file__).parents[3]
        / "alembic/versions/7b42c9d1e805_retire_unimplemented_training_jobs.py"
    )
    spec = importlib.util.spec_from_file_location("retire_training", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()
    with Session(engine) as db:
        job = db.get(CrystalTrainingJob, "job")
        assert job.status == expected
        if status != "completed":
            assert job.completed_at is not None


@pytest.mark.asyncio
async def test_cancel_does_not_overwrite_concurrently_finished_job(engine, monkeypatch):
    insert_job(engine)
    with Session(engine) as stale:
        cached = stale.get(CrystalTrainingJob, "job")
        stale.commit()
        monkeypatch.setattr(service, "get_job", AsyncMock(return_value=cached))
        monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
        with Session(engine) as other:
            other.get(CrystalTrainingJob, "job").status = "failed"
            other.commit()
        with pytest.raises(HTTPException) as error:
            await service.cancel_job(AsyncSessionAdapter(stale), user_id="user", job_id="job")
        assert error.value.status_code == 409
    with Session(engine) as db:
        assert db.get(CrystalTrainingJob, "job").status == "failed"
