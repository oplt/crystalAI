"""Durable industrial delivery state transitions and observed capability."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.inspections.models import (
    ExecutionStatus,
    InspectionDecision,
)
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
    IndustrialConnectionStatus,
    IndustrialDeliveryStatus,
)
from backend.modules.crystal.integrations.repository import IndustrialRepository

TRIGGER_EXPIRY_SECONDS_FLOOR = 1
TRIGGER_EXPIRY_SECONDS_CEILING = 86_400
DEFAULT_TRIGGER_EXPIRY_SECONDS = 300
MAX_DELIVERY_ATTEMPTS = 12
DELIVERY_BACKOFF_SECONDS = 5.0
CAPABILITY_TTL_SECONDS = 300.0


@dataclass(frozen=True)
class BrokerAcknowledgement:
    """Broker-level acknowledgement recorded separately from downstream ACKs."""

    broker_message_id: str | None
    acknowledged_at: datetime


class IndustrialDeliveryPublisher(Protocol):
    """Transport port owned by the factory-local edge connector."""

    def publish_result(
        self, *, topic: str, qos: int, payload: bytes
    ) -> BrokerAcknowledgement: ...


def build_delivery_payload(
    trigger: CrystalIndustrialTrigger, inspection: Any = None
) -> dict[str, Any]:
    execution_status = getattr(inspection, "execution_status", None)
    if execution_status == ExecutionStatus.COMPLETED.value:
        status, busy = "completed", False
    elif execution_status == ExecutionStatus.FAILED.value or trigger.status == "error":
        status, busy = "failed", False
    else:
        status, busy = "queued", True
    return {
        "sequence_id": trigger.sequence_id,
        "product_id": trigger.product_id,
        "batch_id": trigger.batch_id,
        "inspection_id": trigger.inspection_id,
        "status": status,
        "ready": True,
        "busy": busy,
        "result": getattr(inspection, "decision", None)
        or (InspectionDecision.ERROR.value if status == "failed" else None),
        "error": getattr(inspection, "error_message", None) or trigger.error_message,
        "ack_required": True,
    }


def resolve_trigger_expiry_seconds(timeout_settings: dict[str, Any]) -> int:
    raw = (timeout_settings or {}).get("trigger_expiry_seconds")
    if raw is None:
        return DEFAULT_TRIGGER_EXPIRY_SECONDS
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail="trigger_expiry_seconds must be an integer."
        ) from exc
    if not TRIGGER_EXPIRY_SECONDS_FLOOR <= value <= TRIGGER_EXPIRY_SECONDS_CEILING:
        raise HTTPException(
            status_code=422,
            detail=(
                "trigger_expiry_seconds must be between "
                f"{TRIGGER_EXPIRY_SECONDS_FLOOR} and {TRIGGER_EXPIRY_SECONDS_CEILING}."
            ),
        )
    return value


def resolve_trigger_expiry(
    *,
    timeout_settings: dict[str, Any],
    issued_at: datetime | None,
    expires_at: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    """Bound trigger expiry so stale replays cannot actuate a later product."""
    issued = _as_utc(issued_at)
    expires = _as_utc(expires_at)
    ttl = resolve_trigger_expiry_seconds(timeout_settings)
    if expires is None and issued is not None:
        expires = issued + timedelta(seconds=ttl)
    if expires is not None:
        floor = datetime.now(UTC) + timedelta(seconds=TRIGGER_EXPIRY_SECONDS_FLOOR)
        expires = max(expires, floor)
    return issued, expires


def trigger_is_expired(
    trigger: CrystalIndustrialTrigger, *, now: datetime | None = None
) -> bool:
    expires_at = getattr(trigger, "expires_at", None)
    if expires_at is None:
        return False
    moment = _as_utc(now) or datetime.now(UTC)
    return moment >= _as_utc(expires_at)


def apply_capability_report(
    integration: CrystalIndustrialIntegration,
    *,
    protocol: str,
    connected: bool,
    heartbeat: bool,
    detail: str | None,
    failure_detail: str | None,
    error_type: str | None,
    reported_by: str,
    now: datetime | None = None,
) -> CrystalIndustrialIntegration:
    """Record observed capability; never fabricate connectivity states."""
    moment = _as_utc(now) or datetime.now(UTC)
    capability = {
        "protocol": protocol,
        "live_connection_supported": True,
        "connected": bool(connected),
        "heartbeat": bool(heartbeat),
        "detail": detail,
        "failure_detail": failure_detail or detail,
        "error_type": error_type,
        "reported_by": reported_by,
        "reported_at": moment.isoformat(),
    }
    integration.capability_json = capability
    integration.last_report_at = moment
    if connected:
        integration.status = IndustrialConnectionStatus.CONNECTED.value
        integration.last_error = None
        if heartbeat:
            integration.last_heartbeat_at = moment
    else:
        integration.status = (
            IndustrialConnectionStatus.DEGRADED.value
            if integration.status == IndustrialConnectionStatus.CONNECTED.value
            else IndustrialConnectionStatus.ERROR.value
        )
        integration.last_error = failure_detail or detail or "Connector reported no connection."
    return integration


def capability_is_recent(
    integration: CrystalIndustrialIntegration, *, now: datetime | None = None
) -> bool:
    reported_at = getattr(integration, "last_report_at", None)
    if reported_at is None:
        return False
    moment = _as_utc(now) or datetime.now(UTC)
    reported = _as_utc(reported_at)
    if reported is None:
        return False
    return (moment - reported).total_seconds() <= CAPABILITY_TTL_SECONDS


async def record_broker_ack(
    delivery: CrystalIndustrialDelivery,
    *,
    broker_message_id: str | None,
    now: datetime | None = None,
) -> CrystalIndustrialDelivery:
    """Mark a delivery delivered only once the broker acknowledged the publish."""
    moment = _as_utc(now) or datetime.now(UTC)
    delivery.broker_message_id = broker_message_id or delivery.broker_message_id
    delivery.broker_acked_at = moment
    delivery.delivered_at = moment
    delivery.status = IndustrialDeliveryStatus.DELIVERED.value
    delivery.last_error = None
    delivery.next_attempt_at = None
    return delivery


async def mark_delivery_failure(
    delivery: CrystalIndustrialDelivery,
    *,
    error_type: str,
    now: datetime | None = None,
) -> CrystalIndustrialDelivery:
    moment = _as_utc(now) or datetime.now(UTC)
    delivery.attempt_count = int(delivery.attempt_count or 0) + 1
    delivery.last_error = f"delivery publish failed: {error_type}"
    if delivery.attempt_count >= MAX_DELIVERY_ATTEMPTS:
        delivery.status = IndustrialDeliveryStatus.FAILED.value
    delivery.next_attempt_at = moment + timedelta(seconds=DELIVERY_BACKOFF_SECONDS)
    return delivery


async def acknowledge_downstream(
    db: AsyncSession,
    repo: IndustrialRepository,
    integration: CrystalIndustrialIntegration,
    *,
    sequence_id: str,
    product_id: str | None,
) -> CrystalIndustrialDelivery:
    """Apply a downstream acknowledgement only for the matching published sequence."""
    delivery = await repo.find_delivery_by_key(
        integration_id=integration.id, sequence_id=sequence_id, for_update=True
    )
    if delivery is None:
        raise HTTPException(
            status_code=409,
            detail="Acknowledgement sequence does not match any known delivery.",
        )
    payload = dict(delivery.payload_json or {})
    payload_sequence = str(payload.get("sequence_id") or "")
    trigger = await repo.find_sequence_trigger(
        integration_id=integration.id, sequence_id=sequence_id
    )
    if payload_sequence != sequence_id or trigger is None:
        raise HTTPException(
            status_code=409,
            detail="Acknowledgement sequence does not match the delivery payload.",
        )
    if (
        product_id is not None
        and trigger.product_id is not None
        and product_id != trigger.product_id
    ):
        raise HTTPException(
            status_code=409,
            detail="Acknowledgement product does not match the delivered trigger.",
        )
    if delivery.status == IndustrialDeliveryStatus.ACKNOWLEDGED.value:
        return delivery
    if delivery.status != IndustrialDeliveryStatus.DELIVERED.value:
        raise HTTPException(
            status_code=409,
            detail="Delivery has not been acknowledged by the broker yet.",
        )
    delivery.status = IndustrialDeliveryStatus.ACKNOWLEDGED.value
    delivery.acknowledged_at = datetime.now(UTC)
    return delivery


async def publish_pending_results(
    db: AsyncSession,
    repo: IndustrialRepository,
    integration: CrystalIndustrialIntegration,
    publisher: IndustrialDeliveryPublisher,
    *,
    limit: int = 100,
    result_topic: str,
    publish_qos: int,
) -> int:
    """Publish durable pending results; broker acks alone mark deliveries delivered."""
    pending = await repo.list_pending_deliveries(integration.id, limit=limit)
    published = 0
    for delivery in pending:
        payload = dict(delivery.payload_json or {})
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        try:
            acknowledgement = publisher.publish_result(
                topic=result_topic, qos=publish_qos, payload=body
            )
        except Exception as exc:
            await mark_delivery_failure(delivery, error_type=type(exc).__name__)
            continue
        await record_broker_ack(
            delivery,
            broker_message_id=acknowledgement.broker_message_id,
            now=acknowledgement.acknowledged_at,
        )
        published += 1
    await db.flush()
    return published


def _as_utc(value: Any) -> datetime | None:
    if value is None or not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
