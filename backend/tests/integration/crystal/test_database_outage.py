import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
async def test_database_connection_loss_is_surfaced_and_fresh_session_recovers(migrated_db):
    config, db = migrated_db
    backend_pid = await db.scalar(text("SELECT pg_backend_pid()"))
    admin_url = make_url(config.get_main_option("sqlalchemy.url")).set(
        drivername="postgresql"
    )
    admin = await asyncpg.connect(admin_url.render_as_string(False))
    try:
        await admin.execute("SELECT pg_terminate_backend($1)", backend_pid)
    finally:
        await admin.close()

    with pytest.raises(SQLAlchemyError):
        await db.execute(text("SELECT 1"))

    fresh_sessions = async_sessionmaker(bind=db.bind, expire_on_commit=False)
    async with fresh_sessions() as fresh:
        assert await fresh.scalar(text("SELECT 1")) == 1
