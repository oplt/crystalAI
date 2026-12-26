"""Membership persistence used by installation administration."""

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.models import CrystalWorkspaceMember
from backend.modules.crystal.repository import workspace_select


async def membership_roles(db: AsyncSession, user_ids: list[str]) -> dict[str, str]:
    if not user_ids:
        return {}
    rows = (
        await db.scalars(
            workspace_select(CrystalWorkspaceMember).where(
                CrystalWorkspaceMember.user_id.in_(user_ids),
                CrystalWorkspaceMember.active.is_(True),
            )
        )
    ).all()
    return {row.user_id: row.role for row in rows}


async def set_membership(db: AsyncSession, user_id: str, role: str | None) -> None:
    member = await db.get(CrystalWorkspaceMember, user_id)
    if member is None:
        if role is not None:
            db.add(CrystalWorkspaceMember(user_id=user_id, role=role, active=True))
    else:
        member.active = role is not None
        if role is not None:
            member.role = role
