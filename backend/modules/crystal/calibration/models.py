"""SQLAlchemy models for immutable, approved calibration versions."""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, synonym

from backend.core.db.base import Base
from backend.modules.crystal.models import WorkspaceScoped


class CalibrationStatus(StrEnum):
    """Lifecycle states for a calibration version."""

    UPLOADED = "uploaded"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class CrystalCalibration(WorkspaceScoped, Base):
    """A versioned station/camera/lens calibration and uncertainty budget."""

    __tablename__ = "crystal_calibrations"
    __table_args__ = (
        Index(
            "uq_crystal_calibrations_scope_version",
            "station_id",
            "camera_id",
            "lens_id",
            "version",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_crystal_calibrations_station_camera", "station_id", "camera_id"),
        Index("ix_crystal_calibrations_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    station_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_stations.id", ondelete="CASCADE"), nullable=False
    )
    camera_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crystal_cameras.id", ondelete="CASCADE"), nullable=True
    )
    lens_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    version: Mapped[str] = mapped_column(String(128), nullable=False)
    geometry_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    uncertainty_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    geometry = synonym("geometry_json")
    uncertainty = synonym("uncertainty_json")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=CalibrationStatus.UPLOADED.value
    )
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    approved_by_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
