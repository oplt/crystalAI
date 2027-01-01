from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base
from backend.modules.crystal.models import WorkspaceScoped

TRIGGER_EXPIRY_SECONDS_FLOOR = 1
TRIGGER_EXPIRY_SECONDS_CEILING = 86_400


class IndustrialConnectionStatus(StrEnum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONFIG_VALID = "config_valid"
    CONNECTED = "connected"
    DEGRADED = "degraded"
    ERROR = "error"


class IndustrialDeliveryStatus(StrEnum):
    PENDING = "pending"
    DELIVERED = "delivered"
    FAILED = "failed"
    ACKNOWLEDGED = "acknowledged"


class CrystalIndustrialIntegration(WorkspaceScoped, Base):
    __tablename__ = "crystal_industrial_integrations"
    __table_args__ = (UniqueConstraint("name", name="uq_crystal_industrial_integrations_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    station_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    protocol: Mapped[str] = mapped_column(String(16), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(1024), nullable=False)
    node_mappings_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    handshake_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    timeout_settings_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=IndustrialConnectionStatus.DISCONNECTED.value
    )
    encrypted_credentials: Mapped[str | None] = mapped_column(Text, nullable=True)
    certificate_pem: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_report_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    capability_json: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'::json")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class CrystalIndustrialTrigger(WorkspaceScoped, Base):
    __tablename__ = "crystal_industrial_triggers"
    __table_args__ = (
        UniqueConstraint(
            "integration_id", "sequence_id", name="uq_crystal_industrial_trigger_sequence"
        ),
        Index("ix_crystal_industrial_triggers_integration_id", "integration_id"),
        Index("ix_crystal_industrial_triggers_inspection_id", "inspection_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    integration_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("crystal_industrial_integrations.id", ondelete="CASCADE"),
        nullable=False,
    )
    inspection_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    sequence_id: Mapped[str] = mapped_column(String(128), nullable=False)
    product_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    batch_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="received")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class CrystalIndustrialDelivery(WorkspaceScoped, Base):
    __tablename__ = "crystal_industrial_deliveries"
    __table_args__ = (
        UniqueConstraint("trigger_id", "delivery_key", name="uq_crystal_industrial_delivery_key"),
        Index("ix_crystal_industrial_deliveries_trigger_id", "trigger_id"),
        Index("ix_crystal_industrial_deliveries_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    trigger_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_industrial_triggers.id", ondelete="CASCADE"), nullable=False
    )
    delivery_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=IndustrialDeliveryStatus.PENDING.value
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    broker_message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    broker_acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ack_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    acknowledged_by_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ack_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
