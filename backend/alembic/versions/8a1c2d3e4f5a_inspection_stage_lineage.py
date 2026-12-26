"""add explicit inspection result stage lineage fields

Revision ID: 8a1c2d3e4f5a
Revises: 505f8e3a40c9
Create Date: 2026-12-26 18:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "8a1c2d3e4f5a"
down_revision: Union[str, Sequence[str], None] = "505f8e3a40c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "crystal_inspection_results",
        sa.Column("recipe_version_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "crystal_inspection_results",
        sa.Column("recipe_checksum", sa.String(length=256), nullable=True),
    )
    op.add_column(
        "crystal_inspection_results",
        sa.Column("contract_version", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "crystal_inspection_results",
        sa.Column("attempt_generation", sa.Integer(), nullable=True),
    )
    op.add_column(
        "crystal_inspection_results",
        sa.Column("transforms_json", sa.JSON(), nullable=True),
    )
    op.add_column(
        "crystal_inspection_results",
        sa.Column("calibrations_json", sa.JSON(), nullable=True),
    )
    op.add_column(
        "crystal_inspection_results",
        sa.Column("artifacts_json", sa.JSON(), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE crystal_inspection_results "
            "SET transforms_json = '[]'::json, "
            "calibrations_json = '[]'::json, "
            "artifacts_json = '[]'::json "
            "WHERE transforms_json IS NULL "
            "OR calibrations_json IS NULL "
            "OR artifacts_json IS NULL"
        )
    )
    op.alter_column(
        "crystal_inspection_results",
        "transforms_json",
        existing_type=sa.JSON(),
        nullable=False,
    )
    op.alter_column(
        "crystal_inspection_results",
        "calibrations_json",
        existing_type=sa.JSON(),
        nullable=False,
    )
    op.alter_column(
        "crystal_inspection_results",
        "artifacts_json",
        existing_type=sa.JSON(),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("crystal_inspection_results", "artifacts_json")
    op.drop_column("crystal_inspection_results", "calibrations_json")
    op.drop_column("crystal_inspection_results", "transforms_json")
    op.drop_column("crystal_inspection_results", "attempt_generation")
    op.drop_column("crystal_inspection_results", "contract_version")
    op.drop_column("crystal_inspection_results", "recipe_checksum")
    op.drop_column("crystal_inspection_results", "recipe_version_id")
