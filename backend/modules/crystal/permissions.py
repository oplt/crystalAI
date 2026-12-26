"""Explicit access to one shared workspace, independent of project membership.

No identity, creator field or organization membership implicitly grants access.
Workspace membership is provisioned explicitly by the installation operator.
"""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.models import (
    CRYSTAL_WORKSPACE_ID,
    CrystalRole,
    CrystalWorkspaceMember,
)
from backend.modules.identity.models import User


async def authorize_crystal_operator(
    db: AsyncSession,
    user_id: str,
    *,
    editor: bool = False,
) -> CrystalWorkspaceMember:
    member = await db.scalar(
        select(CrystalWorkspaceMember)
        .join(User, User.id == CrystalWorkspaceMember.user_id)
        .where(
            User.is_active.is_(True),
            CrystalWorkspaceMember.workspace_id == CRYSTAL_WORKSPACE_ID,
            CrystalWorkspaceMember.user_id == user_id,
            CrystalWorkspaceMember.active.is_(True),
        )
    )
    allowed = {CrystalRole.OWNER, CrystalRole.EDITOR} if editor else set(CrystalRole)
    if member is None or member.role not in allowed:
        raise HTTPException(status_code=403, detail="Crystal access denied.")
    return member
