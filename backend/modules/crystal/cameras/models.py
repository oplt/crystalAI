"""Persistence models for cameras and their runtime event envelope."""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base
from backend.modules.crystal.models import WorkspaceScoped


class CameraSourceType(StrEnum):
    """Acquisition source types supported by the standalone runtime."""

    MP4 = "mp4"
    USB = "usb"
    RTSP = "rtsp"


class CameraStatus(StrEnum):
    """Control-plane camera lifecycle state."""

    ACTIVE = "active"
    INACTIVE = "inactive"
    OFFLINE = "offline"
    ERROR = "error"


class CrystalCamera(WorkspaceScoped, Base):
    """Workspace-scoped camera and its latest runtime health/preview state."""

    __tablename__ = "crystal_cameras"
    __table_args__ = (
        Index("ix_crystal_cameras_station_id", "station_id"),
        Index("ix_crystal_cameras_token_hash", "token_hash", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    station_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_stations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)
    source_config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=CameraStatus.ACTIVE.value
    )
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    token_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    health_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    preview_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    preview_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    preview_content_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="image/jpeg"
    )
    preview_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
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


class CrystalCameraEvent(WorkspaceScoped, Base):
    """Idempotent runtime event and the inspection it produced or updated."""

    __tablename__ = "crystal_camera_events"
    __table_args__ = (
        UniqueConstraint("camera_id", "event_id", name="uq_crystal_camera_events_camera_event"),
        Index(
            "ix_crystal_camera_events_latest",
            "camera_id",
            "acquired_at",
            "created_at",
            "frame_number",
        ),
        Index("ix_crystal_camera_events_camera_created", "camera_id", "created_at"),
        Index("ix_crystal_camera_events_inspection_id", "inspection_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    camera_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_cameras.id", ondelete="CASCADE"), nullable=False
    )
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    inspection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crystal_inspections.id", ondelete="SET NULL"), nullable=True
    )
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    frame_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    health_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
