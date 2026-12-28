"""Workspace-scoped persistence for industrial integrations and deliveries."""

import hashlib
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
    IndustrialDeliveryStatus,
)
from backend.modules.crystal.repository import workspace_select

TRIGGER_LIST_LIMIT = 100
DELIVERY_LIST_LIMIT = 100
PENDING_DELIVERY_LIMIT = 100


def delivery_key_for(integration_id: str, sequence_id: str) -> str:
    canonical = f"industrial-delivery:{integration_id}:{sequence_id}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class IndustrialRepository:
    """Database operations for industrial integration use cases."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # Integrations ------------------------------------------------------

    async def list_integrations(self) -> list[CrystalIndustrialIntegration]:
        stmt = workspace_select(CrystalIndustrialIntegration).order_by(
            CrystalIndustrialIntegration.created_at.desc()
        )
        return list((await self.db.execute(stmt)).scalars().all())

    async def get_integration(self, integration_id: str) -> CrystalIndustrialIntegration | None:
        stmt = workspace_select(CrystalIndustrialIntegration).where(
            CrystalIndustrialIntegration.id == integration_id
        )
        return await self.db.scalar(stmt)

    async def find_station_integration(
        self, *, station_id: str | None, protocol: str
    ) -> CrystalIndustrialIntegration | None:
        if not station_id:
            return None
        stmt = workspace_select(CrystalIndustrialIntegration).where(
            CrystalIndustrialIntegration.station_id == station_id,
            CrystalIndustrialIntegration.protocol == protocol,
        )
        return await self.db.scalar(stmt)

    async def add_integration(
        self, entity: CrystalIndustrialIntegration
    ) -> CrystalIndustrialIntegration:
        self.db.add(entity)
        await self.db.flush()
        return entity

    # Triggers -----------------------------------------------------------

    async def get_trigger(self, trigger_id: str) -> CrystalIndustrialTrigger | None:
        stmt = workspace_select(CrystalIndustrialTrigger).where(
            CrystalIndustrialTrigger.id == trigger_id
        )
        return await self.db.scalar(stmt)

    async def find_sequence_trigger(
        self, *, integration_id: str, sequence_id: str
    ) -> CrystalIndustrialTrigger | None:
        stmt = workspace_select(CrystalIndustrialTrigger).where(
            CrystalIndustrialTrigger.integration_id == integration_id,
            CrystalIndustrialTrigger.sequence_id == sequence_id,
        )
        return await self.db.scalar(stmt)

    async def find_inspection_trigger(self, inspection_id: str) -> CrystalIndustrialTrigger | None:
        stmt = workspace_select(CrystalIndustrialTrigger).where(
            CrystalIndustrialTrigger.inspection_id == inspection_id
        )
        return await self.db.scalar(stmt)

    async def list_triggers(
        self, integration_id: str, *, limit: int = TRIGGER_LIST_LIMIT
    ) -> list[CrystalIndustrialTrigger]:
        stmt = (
            workspace_select(CrystalIndustrialTrigger)
            .where(CrystalIndustrialTrigger.integration_id == integration_id)
            .order_by(CrystalIndustrialTrigger.created_at.desc())
            .limit(max(1, min(limit, TRIGGER_LIST_LIMIT)))
        )
        return list((await self.db.execute(stmt)).scalars().all())

    async def create_trigger(self, **values: Any) -> CrystalIndustrialTrigger:
        entity = CrystalIndustrialTrigger(**values)
        self.db.add(entity)
        await self.db.flush()
        return entity

    # Deliveries ---------------------------------------------------------

    async def get_delivery(
        self, delivery_id: str, *, for_update: bool = False
    ) -> CrystalIndustrialDelivery | None:
        stmt = workspace_select(CrystalIndustrialDelivery).where(
            CrystalIndustrialDelivery.id == delivery_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self.db.scalar(stmt)

    async def get_delivery_for_trigger(
        self, trigger_id: str, *, for_update: bool = False
    ) -> CrystalIndustrialDelivery | None:
        stmt = workspace_select(CrystalIndustrialDelivery).where(
            CrystalIndustrialDelivery.trigger_id == trigger_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self.db.scalar(stmt)

    async def find_delivery_by_key(
        self, *, integration_id: str, sequence_id: str, for_update: bool = False
    ) -> CrystalIndustrialDelivery | None:
        stmt = (
            workspace_select(CrystalIndustrialDelivery)
            .join(
                CrystalIndustrialTrigger,
                CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
            )
            .where(
                CrystalIndustrialTrigger.integration_id == integration_id,
                CrystalIndustrialDelivery.delivery_key.in_(
                    (
                        delivery_key_for(integration_id, sequence_id),
                        f"{integration_id}:{sequence_id}",
                    )
                ),
            )
        )
        if for_update:
            stmt = stmt.with_for_update(of=CrystalIndustrialDelivery)
        return await self.db.scalar(stmt)

    async def ensure_delivery(
        self,
        trigger: CrystalIndustrialTrigger,
        payload: dict[str, Any],
        *,
        reset_pending: bool = True,
    ) -> CrystalIndustrialDelivery:
        delivery = await self.get_delivery_for_trigger(trigger.id, for_update=True)
        if delivery is None:
            delivery = CrystalIndustrialDelivery(
                trigger_id=trigger.id,
                delivery_key=delivery_key_for(trigger.integration_id, trigger.sequence_id),
                payload_json=payload,
            )
            self.db.add(delivery)
            await self.db.flush()
            return delivery
        if reset_pending and delivery.payload_json != payload:
            delivery.payload_json = payload
            delivery.status = IndustrialDeliveryStatus.PENDING.value
            delivery.delivered_at = None
            delivery.broker_acked_at = None
            delivery.broker_message_id = None
            delivery.acknowledged_at = None
            delivery.last_error = None
        await self.db.flush()
        return delivery

    async def add_delivery(self, delivery: CrystalIndustrialDelivery) -> CrystalIndustrialDelivery:
        self.db.add(delivery)
        await self.db.flush()
        return delivery

    async def list_deliveries(
        self, integration_id: str, *, limit: int = DELIVERY_LIST_LIMIT
    ) -> list[CrystalIndustrialDelivery]:
        stmt = (
            workspace_select(CrystalIndustrialDelivery)
            .join(
                CrystalIndustrialTrigger,
                CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
            )
            .where(CrystalIndustrialTrigger.integration_id == integration_id)
            .order_by(CrystalIndustrialDelivery.created_at.desc())
            .limit(max(1, min(limit, DELIVERY_LIST_LIMIT)))
        )
        return list((await self.db.execute(stmt)).scalars().all())

    async def list_pending_deliveries(
        self, integration_id: str, *, limit: int = PENDING_DELIVERY_LIMIT
    ) -> list[CrystalIndustrialDelivery]:
        stmt = (
            workspace_select(CrystalIndustrialDelivery)
            .join(
                CrystalIndustrialTrigger,
                CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
            )
            .where(
                CrystalIndustrialTrigger.integration_id == integration_id,
                CrystalIndustrialDelivery.status == IndustrialDeliveryStatus.PENDING.value,
                CrystalIndustrialDelivery.payload_json["status"]
                .as_string()
                .in_(("completed", "failed")),
                or_(
                    CrystalIndustrialDelivery.next_attempt_at.is_(None),
                    CrystalIndustrialDelivery.next_attempt_at <= datetime.now(UTC),
                ),
            )
            .order_by(CrystalIndustrialDelivery.created_at.asc())
            .limit(max(1, min(limit, PENDING_DELIVERY_LIMIT)))
        )
        return list((await self.db.execute(stmt)).scalars().all())

    async def list_pending_deliveries_with_triggers(
        self, integration_id: str, *, limit: int = PENDING_DELIVERY_LIMIT
    ) -> list[tuple[CrystalIndustrialDelivery, CrystalIndustrialTrigger]]:
        stmt = (
            workspace_select(CrystalIndustrialDelivery)
            .add_columns(CrystalIndustrialTrigger)
            .join(
                CrystalIndustrialTrigger,
                CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
            )
            .where(
                CrystalIndustrialTrigger.workspace_id == CrystalIndustrialDelivery.workspace_id,
                CrystalIndustrialTrigger.integration_id == integration_id,
                CrystalIndustrialDelivery.status == IndustrialDeliveryStatus.PENDING.value,
                CrystalIndustrialDelivery.payload_json["status"]
                .as_string()
                .in_(("completed", "failed")),
                or_(
                    CrystalIndustrialDelivery.next_attempt_at.is_(None),
                    CrystalIndustrialDelivery.next_attempt_at <= datetime.now(UTC),
                ),
            )
            .order_by(CrystalIndustrialDelivery.created_at.asc())
            .limit(max(1, min(limit, PENDING_DELIVERY_LIMIT)))
        )
        return [(delivery, trigger) for delivery, trigger in (await self.db.execute(stmt)).all()]

    async def claim_replay_deliveries(
        self, integration_id: str, *, limit: int = PENDING_DELIVERY_LIMIT
    ) -> list[CrystalIndustrialDelivery]:
        stmt = (
            workspace_select(CrystalIndustrialDelivery)
            .join(
                CrystalIndustrialTrigger,
                CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
            )
            .where(
                CrystalIndustrialTrigger.integration_id == integration_id,
                CrystalIndustrialDelivery.status.in_(
                    {
                        IndustrialDeliveryStatus.PENDING.value,
                        IndustrialDeliveryStatus.FAILED.value,
                    }
                ),
                CrystalIndustrialDelivery.payload_json["status"]
                .as_string()
                .in_(("completed", "failed")),
            )
            .order_by(CrystalIndustrialDelivery.created_at.asc())
            .limit(max(1, min(limit, PENDING_DELIVERY_LIMIT)))
            .with_for_update(of=CrystalIndustrialDelivery)
        )
        items = list((await self.db.execute(stmt)).scalars().all())
        now = datetime.now(UTC)
        for item in items:
            item.status = IndustrialDeliveryStatus.PENDING.value
            item.attempt_count = 0
            item.next_attempt_at = now
            item.last_error = None
        return items
