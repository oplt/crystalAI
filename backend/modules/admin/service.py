"""Admin application use cases; routers only map requests and responses."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.admin.schemas import AdminPermissionsUpdate
from backend.modules.crystal.membership import membership_roles, set_membership
from backend.modules.identity.public import (
    AccountSummary,
    account_counts,
    get_account,
    get_principal,
    list_accounts,
    set_account_active,
    set_account_admin,
)


class AdminService:
    async def roles(self, user_ids: list[str]) -> dict[str, str]:
        return await membership_roles(self.db, user_ids)

    async def update_permissions(
        self, *, user_id: str, admin_id: str, payload: AdminPermissionsUpdate
    ):
        actor = await get_principal(self.db, admin_id, refresh=True)
        if actor is None or not actor.is_active or not actor.is_admin:
            raise HTTPException(status_code=403, detail="Admin access required")
        if user_id == admin_id and not payload.is_admin:
            raise HTTPException(status_code=400, detail="Cannot remove your own admin access")
        target = await get_principal(self.db, user_id, refresh=True, for_update=True)
        if target is None:
            raise HTTPException(status_code=404, detail="User not found")
        if not target.is_active and (payload.is_admin or payload.crystal_role is not None):
            raise HTTPException(
                status_code=409, detail="Activate the account before granting access"
            )
        before = await self.roles([user_id])
        await set_account_admin(self.db, user_id, is_admin=payload.is_admin)
        await set_membership(self.db, user_id, payload.crystal_role)
        await self.audit_repository.log(
            action="admin.update_user_permissions",
            user_id=admin_id,
            resource_type="user",
            resource_id=user_id,
            metadata={
                "before": {"is_admin": target.is_admin, "crystal_role": before.get(user_id)},
                "after": payload.model_dump(),
            },
        )
        await self.db.commit()
        return await self.get_user(user_id)

    def __init__(self, db: AsyncSession):
        self.db = db
        self.audit_repository = AuditRepository(db)

    async def list_users(
        self,
        *,
        page: int,
        page_size: int,
        search: str | None,
    ) -> tuple[list[AccountSummary], int]:
        return await list_accounts(self.db, page=page, page_size=page_size, search=search)

    async def get_user(self, user_id: str) -> AccountSummary | None:
        return await get_account(self.db, user_id)

    async def update_user_status(
        self,
        *,
        user_id: str,
        admin_id: str,
        is_active: bool,
    ) -> AccountSummary | None:
        user = await set_account_active(self.db, user_id, is_active=is_active)
        if user is None:
            return None
        await self.audit_repository.log(
            action="admin.update_user_status",
            user_id=admin_id,
            resource_type="user",
            resource_id=user.id,
            metadata={"is_active": is_active},
        )
        await self.db.commit()
        return user

    async def list_audit_logs(self):
        return await self.audit_repository.list_recent(limit=100)

    async def metrics(self) -> tuple[int, int, int, int]:
        total, verified, active = await account_counts(self.db)
        return total, verified, active, 0
