"""HTTP membership boundary, in addition to service-level authorization."""

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal


async def get_crystal_principal(
    request: Request,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    await authorize_crystal_operator(
        db, principal.id, editor=request.method not in {"GET", "HEAD", "OPTIONS"}
    )
    return principal
