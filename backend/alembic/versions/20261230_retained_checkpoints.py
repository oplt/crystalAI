"""add retained trainable checkpoint fields to model versions

Revision ID: 7f2a9c4e1d83
Revises: 9c30d7a1b4ef
Create Date: 2026-12-30 16:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "7f2a9c4e1d83"
down_revision: Union[str, Sequence[str], None] = "9c30d7a1b4ef"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "crystal_model_versions",
        sa.Column("checkpoint_storage_key", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "crystal_model_versions",
        sa.Column("checkpoint_checksum", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "crystal_model_versions",
        sa.Column("checkpoint_size_bytes", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "crystal_model_versions",
        sa.Column("checkpoint_format", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "crystal_model_versions",
        sa.Column(
            "checkpoint_metadata_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column(
        "crystal_model_versions",
        sa.Column(
            "is_inference_only",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    # Historical ONNX-only versions (no conversion source) are inference-only
    op.execute(
        "UPDATE crystal_model_versions SET is_inference_only = true "
        "WHERE conversion_source_key IS NULL AND checkpoint_storage_key IS NULL"
    )


def downgrade() -> None:
    op.drop_column("crystal_model_versions", "is_inference_only")
    op.drop_column("crystal_model_versions", "checkpoint_metadata_json")
    op.drop_column("crystal_model_versions", "checkpoint_format")
    op.drop_column("crystal_model_versions", "checkpoint_size_bytes")
    op.drop_column("crystal_model_versions", "checkpoint_checksum")
    op.drop_column("crystal_model_versions", "checkpoint_storage_key")
