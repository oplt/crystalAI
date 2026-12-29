"""Queries always constrain the server-selected, shared Crystal workspace."""

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from backend.modules.crystal.models import CRYSTAL_WORKSPACE_ID, WorkspaceScoped


def workspace_select[Record: WorkspaceScoped](model: type[Record]) -> Select[Record]:
    return select(model).where(model.workspace_id == CRYSTAL_WORKSPACE_ID)


async def workspace_get[Record: WorkspaceScoped](
    db: AsyncSession, model: type[Record], identity: str
) -> Record | None:
    # Inspection results use inspection_id as their primary key.
    key = sa_inspect(model).primary_key[0]
    return await db.scalar(workspace_select(model).where(key == identity))
