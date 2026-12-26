import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path
from typing import Any

from backend.alembic.support import reject_unsupported_revision
from sqlalchemy import JSON, pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.core.audit import models as audit_models  # noqa: F401
from backend.core.config import settings
from backend.core.db.base import Base
from backend.modules.admin import models as admin_models  # noqa: F401
from backend.modules.admin.settings import models as settings_models  # noqa: F401
from backend.modules.crystal import models as crystal_workspace_models  # noqa: F401
from backend.modules.crystal.analytics import models as crystal_analytics_models  # noqa: F401
from backend.modules.crystal.calibration import models as crystal_calibration_models  # noqa: F401
from backend.modules.crystal.cameras import models as crystal_cameras_models  # noqa: F401
from backend.modules.crystal.datasets import models as crystal_datasets_models  # noqa: F401
from backend.modules.crystal.inspections import models as crystal_inspections_models  # noqa: F401
from backend.modules.crystal.integrations import models as crystal_industrial_integrations_models  # noqa: F401
from backend.modules.crystal.model_registry import models as crystal_model_registry_models  # noqa: F401
from backend.modules.crystal.recipes import models as crystal_recipes_models  # noqa: F401
from backend.modules.crystal.robotics import models as crystal_robotics_models  # noqa: F401
from backend.modules.crystal.stations import models as crystal_stations_models  # noqa: F401
from backend.modules.crystal.training import models as crystal_training_models  # noqa: F401
from backend.modules.identity import models as identity_models  # noqa: F401
from backend.modules.identity.organizations import models as organization_models  # noqa: F401
from backend.modules.integrations import models as integration_models  # noqa: F401
from backend.modules.mcp import models as mcp_models  # noqa: F401

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata


config.set_main_option("sqlalchemy.url", settings.DATABASE_URL.replace("%", "%%"))


def _normalize_json_default(rendered_default: str) -> str:
    value = rendered_default.strip()
    if value.startswith("(") and value.endswith(")"):
        value = value[1:-1].strip()
    value = value.removesuffix("::json").removesuffix("::jsonb").strip()
    if value.startswith("'") and value.endswith("'"):
        value = value[1:-1].replace("''", "'")
    return value


def compare_server_default(
    _context: Any,
    _inspected_column: Any,
    metadata_column: Any,
    rendered_inspected_default: str | None,
    _metadata_server_default: Any,
    rendered_metadata_default: str | None,
) -> bool | None:
    """Compare JSON defaults as text because PostgreSQL JSON has no equality operator."""
    if isinstance(metadata_column.type, JSON):
        if rendered_metadata_default is None or rendered_inspected_default is None:
            return rendered_metadata_default != rendered_inspected_default
        return _normalize_json_default(rendered_inspected_default) != _normalize_json_default(
            rendered_metadata_default
        )
    return None


# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=compare_server_default,
    )
    current = context.get_context().get_current_revision()
    reject_unsupported_revision(current)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
