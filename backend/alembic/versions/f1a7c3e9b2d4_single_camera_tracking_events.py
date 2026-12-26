"""Persist single-camera tracking and zone events.

Revision ID: f1a7c3e9b2d4
Revises: c2d5e9a1f7b3, c4d8e2f1a903
Create Date: 2026-12-27 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1a7c3e9b2d4"
down_revision: str | Sequence[str] | None = ("c2d5e9a1f7b3", "c4d8e2f1a903")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "crystal_tracking_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("camera_id", sa.String(length=36), nullable=False),
        sa.Column("camera_event_id", sa.String(length=36), nullable=False),
        sa.Column("station_id", sa.String(length=36), nullable=False),
        sa.Column("event_key", sa.String(length=64), nullable=False),
        sa.Column("track_id", sa.String(length=384), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("zone_id", sa.String(length=128), nullable=False),
        sa.Column("zone_name", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("direction", sa.String(length=64), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("x", sa.Float(), nullable=False),
        sa.Column("y", sa.Float(), nullable=False),
        sa.Column("dwell_seconds", sa.Float(), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=False),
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
        sa.CheckConstraint(
            "event_type IN ('line_crossing', 'zone_enter', 'zone_exit', 'dwell')",
            name="ck_crystal_tracking_events_type",
        ),
        sa.ForeignKeyConstraint(
            ["camera_event_id"], ["crystal_camera_events.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["camera_id"], ["crystal_cameras.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["station_id"], ["crystal_stations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "camera_id", "event_key", name="uq_crystal_tracking_events_camera_event_key"
        ),
    )
    op.create_index(
        "ix_crystal_tracking_events_workspace_id",
        "crystal_tracking_events",
        ["workspace_id"],
    )
    op.create_index(
        "ix_crystal_tracking_events_workspace_occurred",
        "crystal_tracking_events",
        ["workspace_id", "occurred_at"],
    )
    op.create_index(
        "ix_crystal_tracking_events_workspace_station_occurred",
        "crystal_tracking_events",
        ["workspace_id", "station_id", "occurred_at"],
    )
    op.create_index(
        "ix_crystal_tracking_events_workspace_camera_occurred",
        "crystal_tracking_events",
        ["workspace_id", "camera_id", "occurred_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_crystal_tracking_events_workspace_camera_occurred",
        table_name="crystal_tracking_events",
    )
    op.drop_index(
        "ix_crystal_tracking_events_workspace_station_occurred",
        table_name="crystal_tracking_events",
    )
    op.drop_index(
        "ix_crystal_tracking_events_workspace_id",
        table_name="crystal_tracking_events",
    )
    op.drop_index(
        "ix_crystal_tracking_events_workspace_occurred",
        table_name="crystal_tracking_events",
    )
    op.drop_table("crystal_tracking_events")
