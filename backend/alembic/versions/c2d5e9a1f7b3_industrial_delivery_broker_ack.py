"""Industrial connector capability reports and broker-level delivery acknowledgements.

Revision ID: c2d5e9a1f7b3
Revises: a6c8e1f3b205
Create Date: 2026-12-27 10:15:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c2d5e9a1f7b3"
down_revision: Union[str, Sequence[str], None] = "a6c8e1f3b205"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "crystal_industrial_integrations",
        sa.Column("last_report_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "crystal_industrial_integrations",
        sa.Column(
            "capability_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'::json"),
        ),
    )
    op.add_column(
        "crystal_industrial_triggers",
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "crystal_industrial_triggers",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "crystal_industrial_deliveries",
        sa.Column("broker_message_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "crystal_industrial_deliveries",
        sa.Column("broker_acked_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("crystal_industrial_deliveries", "broker_acked_at")
    op.drop_column("crystal_industrial_deliveries", "broker_message_id")
    op.drop_column("crystal_industrial_triggers", "expires_at")
    op.drop_column("crystal_industrial_triggers", "issued_at")
    op.drop_column("crystal_industrial_integrations", "capability_json")
    op.drop_column("crystal_industrial_integrations", "last_report_at")
