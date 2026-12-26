"""Disposable PostgreSQL fixtures for integration and migration tests."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from alembic import command
from backend.core.config import settings

BACKEND_ROOT = Path(__file__).resolve().parents[2]


@pytest_asyncio.fixture
async def migrated_db(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest):
    """Provision a uniquely named database migrated to the requested revision."""
    url = make_url(os.environ["DATABASE_URL"])
    if url.port == 1 and url.database == "unused":
        pytest.skip("Requires disposable PostgreSQL with pgvector")

    name = f"test_backend_{uuid4().hex}"
    async with AsyncExitStack() as cleanup:
        admin = await asyncpg.connect(
            url.set(drivername="postgresql", database="postgres").render_as_string(False)
        )
        cleanup.push_async_callback(admin.close)
        await admin.execute(f'CREATE DATABASE "{name}"')
        cleanup.push_async_callback(admin.execute, f'DROP DATABASE "{name}" WITH (FORCE)')

        db_url = url.set(database=name)
        monkeypatch.setattr(settings, "DATABASE_URL", db_url.render_as_string(False))
        config = Config()
        config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
        config.set_main_option("sqlalchemy.url", db_url.render_as_string(False).replace("%", "%%"))
        await asyncio.to_thread(command.upgrade, config, getattr(request, "param", "head"))

        engine = create_async_engine(db_url)
        cleanup.push_async_callback(engine.dispose)
        async with AsyncSession(engine, expire_on_commit=False) as database:
            yield config, database
