"""Add an owner token to training outbox dispatch leases.

Revision ID: e7a91c4d2f60
Revises: 9b2d4e6f8a0c
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7a91c4d2f60"
down_revision: str | Sequence[str] | None = "9b2d4e6f8a0c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crystal_training_outbox",
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("crystal_training_outbox", "lease_owner")
