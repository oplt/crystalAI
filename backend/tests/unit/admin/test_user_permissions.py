from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.admin import service as admin_service_module
from backend.modules.admin.schemas import AdminPermissionsUpdate
from backend.modules.admin.service import AdminService
from fastapi import HTTPException


def _principal(user_id: str, *, is_admin: bool, is_active: bool = True):
    return SimpleNamespace(id=user_id, is_admin=is_admin, is_active=is_active)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["owner", "editor", "viewer", None])
async def test_admin_can_grant_and_revoke_workspace_roles(role, monkeypatch):
    actor = _principal("admin", is_admin=True)
    target = _principal("target", is_admin=False)
    summary = _principal("target", is_admin=True)
    db = SimpleNamespace(commit=AsyncMock())
    get_principal = AsyncMock(side_effect=[actor, target])
    get_account = AsyncMock(return_value=summary)
    membership_roles = AsyncMock(return_value={"target": "viewer"})
    set_membership = AsyncMock()
    set_account_admin = AsyncMock()
    audit_log = AsyncMock()
    monkeypatch.setattr(admin_service_module, "get_principal", get_principal)
    monkeypatch.setattr(admin_service_module, "get_account", get_account)
    monkeypatch.setattr(admin_service_module, "membership_roles", membership_roles)
    monkeypatch.setattr(admin_service_module, "set_membership", set_membership)
    monkeypatch.setattr(admin_service_module, "set_account_admin", set_account_admin)
    monkeypatch.setattr(admin_service_module.AuditRepository, "log", audit_log)

    result = await AdminService(db).update_permissions(
        user_id="target",
        admin_id="admin",
        payload=AdminPermissionsUpdate(is_admin=True, crystal_role=role),
    )

    assert result is summary
    set_account_admin.assert_awaited_once_with(db, "target", is_admin=True)
    set_membership.assert_awaited_once_with(db, "target", role)
    audit_log.assert_awaited_once()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_admin_cannot_revoke_own_global_admin_role(monkeypatch):
    actor = _principal("admin", is_admin=True)
    get_principal = AsyncMock(return_value=actor)
    set_account_admin = AsyncMock()
    monkeypatch.setattr(admin_service_module, "get_principal", get_principal)
    monkeypatch.setattr(admin_service_module, "set_account_admin", set_account_admin)

    with pytest.raises(HTTPException) as error:
        await AdminService(SimpleNamespace()).update_permissions(
            user_id="admin",
            admin_id="admin",
            payload=AdminPermissionsUpdate(is_admin=False, crystal_role="viewer"),
        )

    assert error.value.status_code == 400
    set_account_admin.assert_not_awaited()


@pytest.mark.asyncio
async def test_inactive_account_cannot_receive_permissions(monkeypatch):
    actor = _principal("admin", is_admin=True)
    target = _principal("target", is_admin=False, is_active=False)
    get_principal = AsyncMock(side_effect=[actor, target])
    set_account_admin = AsyncMock()
    monkeypatch.setattr(admin_service_module, "get_principal", get_principal)
    monkeypatch.setattr(admin_service_module, "set_account_admin", set_account_admin)

    with pytest.raises(HTTPException) as error:
        await AdminService(SimpleNamespace()).update_permissions(
            user_id="target",
            admin_id="admin",
            payload=AdminPermissionsUpdate(is_admin=False, crystal_role="editor"),
        )

    assert error.value.status_code == 409
    set_account_admin.assert_not_awaited()
