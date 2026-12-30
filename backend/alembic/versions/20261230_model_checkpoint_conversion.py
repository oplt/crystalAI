"""store staged checkpoint key during model version conversion

Revision ID: 9c30d7a1b4ef
Revises: 5a77384792ae
Create Date: 2026-12-30 03:45:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "9c30d7a1b4ef"
down_revision: Union[str, Sequence[str], None] = "5a77384792ae"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "crystal_model_versions",
        sa.Column("conversion_source_key", sa.String(length=512), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("crystal_model_versions", "conversion_source_key")
