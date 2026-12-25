"""Remove project tenancy fields from the independent Crystal operational module.

Revision ID: k1f7a8b9c0d1
Revises: 13dd54000ada
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "k1f7a8b9c0d1"
down_revision: str | Sequence[str] | None = "13dd54000ada"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TABLES = (
    ("crystal_datasets", "ix_crystal_datasets_project_id", "uq_crystal_datasets_project_name"),
    ("crystal_industrial_integrations", "ix_crystal_industrial_integrations_project_id", "uq_crystal_industrial_integrations_name"),
    ("crystal_inspections", "ix_crystal_inspections_project_id", "uq_crystal_inspections_idempotency"),
    ("crystal_models", "ix_crystal_models_project_id", "uq_crystal_models_project_name"),
    ("crystal_recipes", "ix_crystal_recipes_project_id", "uq_crystal_recipes_project_name"),
    ("crystal_stations", "ix_crystal_stations_project_id", "uq_crystal_stations_project_name"),
    ("crystal_cameras", "ix_crystal_cameras_project_id", None),
    ("crystal_deployments", "ix_crystal_deployments_project_id", None),
    ("crystal_training_jobs", "ix_crystal_training_jobs_project_id", None),
)


def upgrade() -> None:
    for table, index, unique in TABLES:
        if index:
            op.drop_index(index, table_name=table)
        if unique:
            op.drop_constraint(unique, table_name=table, type_="unique")
        op.drop_column(table, "project_id")

    op.create_unique_constraint("uq_crystal_datasets_name", "crystal_datasets", ["name"])
    op.create_unique_constraint("uq_crystal_industrial_integrations_name", "crystal_industrial_integrations", ["name"])
    op.create_unique_constraint("uq_crystal_inspections_idempotency", "crystal_inspections", ["idempotency_key"])
    op.create_unique_constraint("uq_crystal_models_name", "crystal_models", ["name"])
    op.create_unique_constraint("uq_crystal_recipes_name", "crystal_recipes", ["name"])
    op.create_unique_constraint("uq_crystal_stations_name", "crystal_stations", ["name"])


def downgrade() -> None:
    for table, _index, _unique in TABLES:
        op.add_column(table, sa.Column("project_id", sa.String(length=128), nullable=True))

