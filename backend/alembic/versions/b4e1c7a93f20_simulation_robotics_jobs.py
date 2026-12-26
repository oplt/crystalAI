"""Add simulation robotics configurations, jobs, and results.

Revision ID: b4e1c7a93f20
Revises: f1a7c3e9b2d4
Create Date: 2026-12-26 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4e1c7a93f20"
down_revision: str | None = "f1a7c3e9b2d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "crystal_robotics_configurations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("station_id", sa.String(length=36), nullable=False),
        sa.Column("camera_id", sa.String(length=36), nullable=False),
        sa.Column("calibration_version_id", sa.String(length=36), nullable=False),
        sa.Column("calibration_checksum", sa.String(length=64), nullable=False),
        sa.Column("calibration_snapshot_checksum", sa.String(length=64), nullable=False),
        sa.Column("configuration_checksum", sa.String(length=64), nullable=False),
        sa.Column("configuration_json", sa.JSON(), nullable=False),
        sa.Column("pixel_sigma_px", sa.Float(), nullable=False),
        sa.Column("depth_sigma_m", sa.Float(), nullable=False),
        sa.Column("max_observation_age_seconds", sa.Float(), nullable=False),
        sa.Column("created_by_id", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.String(length=36), server_default="crystal", nullable=False),
        sa.CheckConstraint("workspace_id = 'crystal'"),
        sa.ForeignKeyConstraint(["station_id"], ["crystal_stations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["camera_id"], ["crystal_cameras.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["calibration_version_id"],
            ["crystal_calibrations.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "station_id",
            "camera_id",
            "name",
            name="uq_crystal_robotics_config_station_camera_name",
        ),
    )
    op.create_index(
        "ix_crystal_robotics_configurations_workspace_id",
        "crystal_robotics_configurations",
        ["workspace_id"],
    )
    op.create_index(
        "ix_crystal_robotics_config_workspace_station",
        "crystal_robotics_configurations",
        ["workspace_id", "station_id"],
    )

    op.create_table(
        "crystal_robotics_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("configuration_id", sa.String(length=36), nullable=False),
        sa.Column("configuration_checksum", sa.String(length=64), nullable=False),
        sa.Column("task", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="queued", nullable=False),
        sa.Column("simulation_frame_id", sa.String(length=128), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("input_json", sa.JSON(), nullable=False),
        sa.Column("created_by_id", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("workspace_id", sa.String(length=36), server_default="crystal", nullable=False),
        sa.CheckConstraint("workspace_id = 'crystal'"),
        sa.CheckConstraint(
            "task IN ('object_localization', 'pose_benchmark')",
            name="ck_crystal_robotics_jobs_task",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'completed', 'failed')",
            name="ck_crystal_robotics_jobs_status",
        ),
        sa.ForeignKeyConstraint(
            ["configuration_id"],
            ["crystal_robotics_configurations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_crystal_robotics_jobs_workspace_id",
        "crystal_robotics_jobs",
        ["workspace_id"],
    )
    op.create_index(
        "ix_crystal_robotics_jobs_workspace_created",
        "crystal_robotics_jobs",
        ["workspace_id", "created_at"],
    )
    op.create_index(
        "ix_crystal_robotics_jobs_workspace_status",
        "crystal_robotics_jobs",
        ["workspace_id", "status"],
    )

    op.create_table(
        "crystal_robotics_results",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("result_type", sa.String(length=32), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.String(length=36), server_default="crystal", nullable=False),
        sa.CheckConstraint("workspace_id = 'crystal'"),
        sa.CheckConstraint(
            "result_type IN ('object_localization', 'pose_benchmark')",
            name="ck_crystal_robotics_results_type",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["crystal_robotics_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", name="uq_crystal_robotics_results_job"),
    )
    op.create_index(
        "ix_crystal_robotics_results_workspace_id",
        "crystal_robotics_results",
        ["workspace_id"],
    )
    op.create_index(
        "ix_crystal_robotics_results_workspace_created",
        "crystal_robotics_results",
        ["workspace_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_crystal_robotics_results_workspace_created",
        table_name="crystal_robotics_results",
    )
    op.drop_index(
        "ix_crystal_robotics_results_workspace_id",
        table_name="crystal_robotics_results",
    )
    op.drop_table("crystal_robotics_results")
    op.drop_index(
        "ix_crystal_robotics_jobs_workspace_status",
        table_name="crystal_robotics_jobs",
    )
    op.drop_index(
        "ix_crystal_robotics_jobs_workspace_created",
        table_name="crystal_robotics_jobs",
    )
    op.drop_index(
        "ix_crystal_robotics_jobs_workspace_id",
        table_name="crystal_robotics_jobs",
    )
    op.drop_table("crystal_robotics_jobs")
    op.drop_index(
        "ix_crystal_robotics_config_workspace_station",
        table_name="crystal_robotics_configurations",
    )
    op.drop_index(
        "ix_crystal_robotics_configurations_workspace_id",
        table_name="crystal_robotics_configurations",
    )
    op.drop_table("crystal_robotics_configurations")
