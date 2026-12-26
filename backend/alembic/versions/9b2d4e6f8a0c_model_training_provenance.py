"""Store training provenance separately from inference metadata.

Revision ID: 9b2d4e6f8a0c
Revises: 8a1c2d3e4f5a
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9b2d4e6f8a0c"
down_revision: str | Sequence[str] | None = "8a1c2d3e4f5a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crystal_model_versions",
        sa.Column("provenance_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )
    versions = sa.table(
        "crystal_model_versions",
        sa.column("id", sa.String()),
        sa.column("metadata_json", sa.JSON()),
        sa.column("provenance_json", sa.JSON()),
    )
    connection = op.get_bind()
    for version_id, metadata in connection.execute(
        sa.select(versions.c.id, versions.c.metadata_json)
    ):
        if not isinstance(metadata, dict) or "training_provenance" not in metadata:
            continue
        inference = dict(metadata)
        provenance = inference.pop("training_provenance")
        connection.execute(
            versions.update()
            .where(versions.c.id == version_id)
            .values(metadata_json=inference, provenance_json=provenance)
        )


def downgrade() -> None:
    op.drop_column("crystal_model_versions", "provenance_json")
