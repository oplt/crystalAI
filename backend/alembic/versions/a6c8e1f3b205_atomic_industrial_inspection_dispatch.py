"""Persist industrial request fingerprints and inspection dispatch events.

Revision ID: a6c8e1f3b205
Revises: e7a91c4d2f60
Create Date: 2026-12-26 18:56:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a6c8e1f3b205"
down_revision: Union[str, Sequence[str], None] = "e7a91c4d2f60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "crystal_industrial_triggers",
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
    )
    op.create_table(
        "crystal_inspection_dispatch_outbox",
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column(
            "inspection_id",
            sa.String(length=36),
            sa.ForeignKey("crystal_inspections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            server_default="crystal",
            nullable=False,
        ),
        sa.CheckConstraint("workspace_id = 'crystal'"),
        sa.PrimaryKeyConstraint("event_id"),
        sa.UniqueConstraint(
            "inspection_id",
            name="uq_crystal_inspection_dispatch_inspection",
        ),
    )
    op.create_index(
        "ix_crystal_inspection_dispatch_outbox_workspace_id",
        "crystal_inspection_dispatch_outbox",
        ["workspace_id"],
    )
    op.create_index(
        "ix_crystal_inspection_dispatch_available",
        "crystal_inspection_dispatch_outbox",
        ["status", "available_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_crystal_inspection_dispatch_available",
        table_name="crystal_inspection_dispatch_outbox",
    )
    op.drop_index(
        "ix_crystal_inspection_dispatch_outbox_workspace_id",
        table_name="crystal_inspection_dispatch_outbox",
    )
    op.drop_table("crystal_inspection_dispatch_outbox")
    op.drop_column("crystal_industrial_triggers", "request_fingerprint")
