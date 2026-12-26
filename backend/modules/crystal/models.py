"""The deliberately shared Crystal workspace and its explicit membership."""

from enum import StrEnum

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base

CRYSTAL_WORKSPACE_ID = "crystal"


class CrystalRole(StrEnum):
    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"


class WorkspaceScoped:
    """All Crystal records belong to the single, server-selected workspace."""

    workspace_id: Mapped[str] = mapped_column(
        String(36),
        CheckConstraint("workspace_id = 'crystal'"),
        default=CRYSTAL_WORKSPACE_ID,
        server_default=CRYSTAL_WORKSPACE_ID,
        nullable=False,
        index=True,
    )


class CrystalWorkspaceMember(WorkspaceScoped, Base):
    __tablename__ = "crystal_workspace_members"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'editor', 'viewer')", name="ck_crystal_member_role"),
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
