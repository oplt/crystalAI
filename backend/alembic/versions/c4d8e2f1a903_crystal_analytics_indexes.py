"""Add composite indexes for server-side Crystal inspection analytics.

Revision ID: c4d8e2f1a903
Revises: a6c8e1f3b205
Create Date: 2026-12-26 19:15:00.000000
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4d8e2f1a903"
down_revision: str | Sequence[str] | None = "a6c8e1f3b205"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_crystal_inspections_workspace_created_at",
        "crystal_inspections",
        ["workspace_id", "created_at"],
    )
    op.create_index(
        "ix_crystal_inspections_workspace_station_created_at",
        "crystal_inspections",
        ["workspace_id", "station_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_crystal_inspections_workspace_station_created_at",
        table_name="crystal_inspections",
    )
    op.drop_index(
        "ix_crystal_inspections_workspace_created_at",
        table_name="crystal_inspections",
    )
