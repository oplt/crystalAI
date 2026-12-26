"""Exercise the camera retention indexes on isolated PostgreSQL."""

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

MIGRATION = (
    Path(__file__).resolve().parents[4]
    / "backend/alembic/versions/b7e91c2d4a60_index_inspection_evidence.py"
)
INDEXES = (
    "ix_crystal_inspections_image_storage_key",
    "ix_crystal_inspections_evidence_retention",
    "ix_crystal_camera_events_latest",
)


@pytest.mark.asyncio
async def test_camera_storage_index_migration_executes_on_postgres(camera_database):
    spec = importlib.util.spec_from_file_location("camera_indexes", MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    async with camera_database() as db:
        connection = await db.connection()
        for name in INDEXES:
            await connection.execute(text(f'DROP INDEX "{name}"'))

        def upgrade(sync_connection):
            migration.op = Operations(MigrationContext.configure(sync_connection))
            migration.upgrade()

        await connection.run_sync(upgrade)
        await db.commit()
