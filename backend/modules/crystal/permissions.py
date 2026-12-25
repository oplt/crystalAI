"""Authorization boundary for the independent Crystal operational module.

Crystal operations are authenticated application operations and are not tenant-
scoped by projects. Resource-level ownership is represented by created_by,
station, recipe and deployment relationships instead.
"""

from sqlalchemy.ext.asyncio import AsyncSession


async def authorize_crystal_operator(
    _db: AsyncSession,
    user_id: str,
    *,
    editor: bool = False,
) -> str:
    del editor
    if not user_id:
        raise ValueError("Crystal operator identity is required.")
    return user_id
