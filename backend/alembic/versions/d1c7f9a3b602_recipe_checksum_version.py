"""Persist recipe checksum format version.

Revision ID: d1c7f9a3b602
Revises: c8f2a4d6b901
Create Date: 2026-12-26 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1c7f9a3b602"
down_revision: str | None = "c8f2a4d6b901"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crystal_recipe_versions",
        sa.Column("checksum_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("crystal_recipe_versions", "checksum_version")
