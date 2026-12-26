"""Persistence operations for camera control-plane records."""

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.cameras.models import CrystalCamera, CrystalCameraEvent
from backend.modules.crystal.repository import workspace_get, workspace_select


class CameraRepository:
    """Camera queries keep all tenancy and idempotency lookups in one boundary."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_by_id(self, camera_id: str) -> CrystalCamera | None:
        return await workspace_get(self.db, CrystalCamera, camera_id)

    async def get_by_token_hash(self, token_hash: str) -> CrystalCamera | None:
        statement = workspace_select(CrystalCamera).where(CrystalCamera.token_hash == token_hash)
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def list_all(self, *, limit: int = 100, offset: int = 0) -> list[CrystalCamera]:
        statement = (
            workspace_select(CrystalCamera)
            .order_by(CrystalCamera.created_at.desc(), CrystalCamera.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def get_event(
        self, camera_id: str, event_id: str, *, for_update: bool = False
    ) -> CrystalCameraEvent | None:
        statement = workspace_select(CrystalCameraEvent).where(
            CrystalCameraEvent.camera_id == camera_id,
            CrystalCameraEvent.event_id == event_id,
        )
        if for_update:
            statement = statement.with_for_update()
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def get_latest_event(self, camera_id: str) -> CrystalCameraEvent | None:
        statement = (
            workspace_select(CrystalCameraEvent)
            .where(CrystalCameraEvent.camera_id == camera_id)
            .order_by(
                CrystalCameraEvent.acquired_at.desc(),
                CrystalCameraEvent.created_at.desc(),
                CrystalCameraEvent.frame_number.desc(),
            )
            .limit(1)
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()
