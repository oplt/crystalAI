"""Persist simulation picking states and evidence.

Revision ID: c8f2a4d6b901
Revises: b4e1c7a93f20
Create Date: 2026-12-26 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8f2a4d6b901"
down_revision: str | None = "b4e1c7a93f20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_crystal_robotics_jobs_task",
        "crystal_robotics_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_crystal_robotics_jobs_task",
        "crystal_robotics_jobs",
        "task IN ('object_localization', 'pose_benchmark', 'simulation_pick')",
    )
    op.drop_constraint(
        "ck_crystal_robotics_jobs_status",
        "crystal_robotics_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_crystal_robotics_jobs_status",
        "crystal_robotics_jobs",
        "status IN ('queued', 'claimed', 'observing', 'estimating_pose', "
        "'planning', 'executing', "
        "'verifying', 'cancel_requested', 'cancelled', 'succeeded', 'completed', 'failed')",
    )
    op.alter_column(
        "crystal_robotics_jobs",
        "status",
        existing_type=sa.String(length=16),
        type_=sa.String(length=24),
        existing_nullable=False,
    )
    op.alter_column(
        "crystal_robotics_jobs",
        "observed_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
        existing_nullable=False,
    )
    op.add_column(
        "crystal_robotics_jobs",
        sa.Column(
            "evidence_json",
            sa.JSON(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
    )
    op.alter_column("crystal_robotics_jobs", "evidence_json", server_default=None)
    op.drop_constraint(
        "ck_crystal_robotics_results_type",
        "crystal_robotics_results",
        type_="check",
    )
    op.create_check_constraint(
        "ck_crystal_robotics_results_type",
        "crystal_robotics_results",
        "result_type IN ('object_localization', 'pose_benchmark', 'simulation_pick')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_crystal_robotics_results_type",
        "crystal_robotics_results",
        type_="check",
    )
    op.create_check_constraint(
        "ck_crystal_robotics_results_type",
        "crystal_robotics_results",
        "result_type IN ('object_localization', 'pose_benchmark')",
    )
    op.drop_column("crystal_robotics_jobs", "evidence_json")
    op.alter_column(
        "crystal_robotics_jobs",
        "observed_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        existing_nullable=True,
    )
    op.alter_column(
        "crystal_robotics_jobs",
        "status",
        existing_type=sa.String(length=24),
        type_=sa.String(length=16),
        existing_nullable=False,
    )
    op.drop_constraint(
        "ck_crystal_robotics_jobs_status",
        "crystal_robotics_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_crystal_robotics_jobs_status",
        "crystal_robotics_jobs",
        "status IN ('queued', 'completed', 'failed')",
    )
    op.drop_constraint(
        "ck_crystal_robotics_jobs_task",
        "crystal_robotics_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_crystal_robotics_jobs_task",
        "crystal_robotics_jobs",
        "task IN ('object_localization', 'pose_benchmark')",
    )
