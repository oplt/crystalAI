"""Durable industrial delivery state transitions and observed capability."""

import hashlib
import json
import logging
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

logger = logging.getLogger(__name__)

TRIGGER_EXPIRY_SECONDS_FLOOR = 1
TRIGGER_EXPIRY_SECONDS_CEILING = 86_400
DEFAULT_TRIGGER_EXPIRY_SECONDS = 300
MAX_DELIVERY_ATTEMPTS = 12
DELIVERY_BACKOFF_SECONDS = 5.0
CAPABILITY_TTL_SECONDS = 300.0


class ConnectionEvidence(Protocol):
    @property
    def last_report_at(self) -> datetime | None: ...

    @property
    def capability_json(self) -> dict: ...


@dataclass(frozen=True)
class BrokerAcknowledgement:
    """Broker-level acknowledgement recorded separately from downstream ACKs."""

    broker_message_id: str
    acknowledged_at: datetime


class IndustrialDeliveryPublisher(Protocol):
    """Transport port owned by the factory-local edge connector."""

    def publish_result(self, *, topic: str, qos: int, payload: bytes) -> BrokerAcknowledgement: ...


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
    event_id = hashlib.sha256(
        f"industrial-result:{trigger.integration_id}:{trigger.sequence_id}".encode()
    ).hexdigest()
    decision = getattr(inspection, "decision", None) or (
        InspectionDecision.ERROR.value if status == "failed" else None
    )
    return {
        "sequence_id": trigger.sequence_id,
        "product_id": trigger.product_id,
        "batch_id": trigger.batch_id,
        "inspection_id": trigger.inspection_id,
        "event_id": event_id,
        "status": status,
        "ready": True,
        "busy": busy,
        "decision": decision,
        "result": decision,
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
    now = datetime.now(UTC)
    issued = _as_utc(issued_at) or now
    expires = _as_utc(expires_at)
    ttl = resolve_trigger_expiry_seconds(timeout_settings)
    if issued > now + timedelta(seconds=300):
        raise HTTPException(status_code=422, detail="Trigger issued_at is too far in the future.")
    if expires is None:
        expires = issued + timedelta(seconds=ttl)
    if expires <= issued:
        raise HTTPException(status_code=422, detail="Trigger expires_at must follow issued_at.")
    expires = min(expires, issued + timedelta(seconds=ttl))
    if expires <= now:
        raise HTTPException(status_code=409, detail="Industrial trigger has expired.")
    return issued, expires


def trigger_is_expired(trigger: CrystalIndustrialTrigger, *, now: datetime | None = None) -> bool:
    expires_at = getattr(trigger, "expires_at", None)
    expires = _as_utc(expires_at)
    if expires is None:
        return False
    moment = _as_utc(now) or datetime.now(UTC)
    return moment >= expires


def apply_capability_report(  # noqa: PLR0913 - explicit observed connector fields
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
    previous_capability = dict(integration.capability_json or {})
    was_connected = bool(previous_capability.get("connected")) or (
        integration.status == IndustrialConnectionStatus.CONNECTED.value
    )
    had_observed_report = bool(previous_capability) or integration.last_report_at is not None
    if connected and had_observed_report and not was_connected:
        try:
            from backend.core.observability import prometheus_metrics  # noqa: PLC0415

            prometheus_metrics.crystal_industrial_reconnects_total.labels(
                protocol=prometheus_metrics.crystal_protocol_label(protocol)
            ).inc()
        except Exception as exc:
            logger.warning("Reconnect metrics export failed error_type=%s", type(exc).__name__)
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


def capability_is_recent(integration: ConnectionEvidence, *, now: datetime | None = None) -> bool:
    reported_at = getattr(integration, "last_report_at", None)
    if reported_at is None:
        return False
    moment = _as_utc(now) or datetime.now(UTC)
    reported = _as_utc(reported_at)
    if reported is None:
        return False
    age_seconds = (moment - reported).total_seconds()
    return 0 <= age_seconds <= CAPABILITY_TTL_SECONDS


def has_recent_connector_report(integration: ConnectionEvidence) -> bool:
    capability = integration.capability_json or {}
    return (
        capability_is_recent(integration)
        and capability.get("protocol") == "mqtt"
        and capability.get("reported_by") == "runtime_connector"
        and capability.get("connected") is True
    )


async def record_broker_ack(
    delivery: CrystalIndustrialDelivery,
    *,
    broker_message_id: str | None,
    protocol: str | None = None,
    now: datetime | None = None,
) -> CrystalIndustrialDelivery:
    """Mark a delivery delivered only once the broker acknowledged the publish."""
    moment = _as_utc(now) or datetime.now(UTC)
    if not broker_message_id:
        raise HTTPException(status_code=422, detail="Broker acknowledgement requires a message id.")
    if delivery.status != IndustrialDeliveryStatus.PENDING.value:
        raise HTTPException(
            status_code=409, detail="Delivery is not pending broker acknowledgement."
        )
    already_acked = getattr(delivery, "broker_acked_at", None) is not None
    delivery.broker_message_id = broker_message_id or delivery.broker_message_id
    delivery.broker_acked_at = moment
    delivery.delivered_at = moment
    delivery.status = IndustrialDeliveryStatus.DELIVERED.value
    delivery.last_error = None
    delivery.next_attempt_at = None
    if not already_acked:
        observe_durable_ack(delivery, ack_type="broker", protocol=protocol, moment=moment)
    return delivery


async def mark_delivery_failure(
    delivery: CrystalIndustrialDelivery,
    *,
    error_type: str,
    protocol: str | None = None,
    now: datetime | None = None,
) -> CrystalIndustrialDelivery:
    moment = _as_utc(now) or datetime.now(UTC)
    delivery.attempt_count = int(delivery.attempt_count or 0) + 1
    delivery.last_error = f"delivery publish failed: {error_type}"
    if delivery.attempt_count >= MAX_DELIVERY_ATTEMPTS:
        delivery.status = IndustrialDeliveryStatus.FAILED.value
        delivery.next_attempt_at = None
    else:
        delivery.next_attempt_at = moment + timedelta(
            seconds=min(DELIVERY_BACKOFF_SECONDS * (2 ** (delivery.attempt_count - 1)), 300)
        )
    try:
        from backend.core.observability import prometheus_metrics  # noqa: PLC0415

        prometheus_metrics.crystal_industrial_delivery_failures_total.labels(
            protocol=prometheus_metrics.crystal_protocol_label(protocol)
        ).inc()
    except Exception as exc:
        logger.warning("Delivery failure metrics export failed error_type=%s", type(exc).__name__)
    return delivery


async def acknowledge_downstream(
    repo: IndustrialRepository,
    integration: CrystalIndustrialIntegration,
    *,
    sequence_id: str,
    product_id: str | None,
    now: datetime | None = None,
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
    moment = _as_utc(now) or datetime.now(UTC)
    delivery.status = IndustrialDeliveryStatus.ACKNOWLEDGED.value
    delivery.acknowledged_at = moment
    delivery.ack_source = "downstream"
    delivery.acknowledged_by_id = None
    delivery.ack_reason = None
    observe_durable_ack(
        delivery,
        ack_type="downstream",
        protocol=integration.protocol,
        moment=moment,
    )
    return delivery


async def publish_pending_results(  # noqa: PLR0913 - explicit transport and delivery inputs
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
    if publish_qos != 1:
        raise HTTPException(status_code=422, detail="Industrial result publication requires QoS 1.")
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
            await mark_delivery_failure(
                delivery, error_type=type(exc).__name__, protocol=integration.protocol
            )
            continue
        await record_broker_ack(
            delivery,
            broker_message_id=acknowledgement.broker_message_id,
            protocol=integration.protocol,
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


def observe_durable_ack(
    delivery: CrystalIndustrialDelivery,
    *,
    ack_type: str,
    protocol: str | None,
    moment: datetime,
) -> None:
    """Export one bounded durable-ACK observation without blocking delivery."""
    try:
        created_at = _as_utc(getattr(delivery, "created_at", None))
        acknowledged_at = _as_utc(moment)
        if created_at is None or acknowledged_at is None:
            return
        duration = (acknowledged_at - created_at).total_seconds()
        if duration < 0:
            return
        from backend.core.observability import prometheus_metrics  # noqa: PLC0415

        bounded_ack_type = ack_type if ack_type in {"broker", "downstream", "manual"} else "unknown"
        prometheus_metrics.crystal_result_durable_ack_duration_seconds.labels(
            ack_type=bounded_ack_type,
            protocol=prometheus_metrics.crystal_protocol_label(protocol),
        ).observe(duration)
    except Exception as exc:  # metrics must never change delivery state
        logger.warning("Durable ACK metrics export failed error_type=%s", type(exc).__name__)
