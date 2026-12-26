"""Persistence models for camera tracking and zone events."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base
from backend.modules.crystal.models import WorkspaceScoped


class CrystalTrackingEvent(WorkspaceScoped, Base):
    """One idempotent single-camera tracking or zone event."""

    __tablename__ = "crystal_tracking_events"
    __table_args__ = (
        UniqueConstraint(
            "camera_id", "event_key", name="uq_crystal_tracking_events_camera_event_key"
        ),
        CheckConstraint(
            "event_type IN ('line_crossing', 'zone_enter', 'zone_exit', 'dwell')",
            name="ck_crystal_tracking_events_type",
        ),
        Index("ix_crystal_tracking_events_workspace_occurred", "workspace_id", "occurred_at"),
        Index(
            "ix_crystal_tracking_events_workspace_station_occurred",
            "workspace_id",
            "station_id",
            "occurred_at",
        ),
        Index(
            "ix_crystal_tracking_events_workspace_camera_occurred",
            "workspace_id",
            "camera_id",
            "occurred_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    camera_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_cameras.id", ondelete="CASCADE"), nullable=False
    )
    camera_event_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_camera_events.id", ondelete="CASCADE"), nullable=False
    )
    station_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_stations.id", ondelete="CASCADE"), nullable=False
    )
    event_key: Mapped[str] = mapped_column(String(64), nullable=False)
    track_id: Mapped[str] = mapped_column(String(384), nullable=False)
    session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    zone_id: Mapped[str] = mapped_column(String(128), nullable=False)
    zone_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str | None] = mapped_column(String(64), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    x: Mapped[float] = mapped_column(Float, nullable=False)
    y: Mapped[float] = mapped_column(Float, nullable=False)
    dwell_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
