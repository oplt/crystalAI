"""Workspace-scoped simulation robotics configurations, jobs, and results."""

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
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base
from backend.modules.crystal.models import WorkspaceScoped


class CrystalRoboticsConfiguration(WorkspaceScoped, Base):
    """Immutable calibrated camera/world configuration for simulation jobs."""

    __tablename__ = "crystal_robotics_configurations"
    __table_args__ = (
        UniqueConstraint(
            "station_id", "camera_id", "name", name="uq_crystal_robotics_config_station_camera_name"
        ),
        Index(
            "ix_crystal_robotics_config_workspace_station",
            "workspace_id",
            "station_id",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    station_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_stations.id", ondelete="CASCADE"), nullable=False
    )
    camera_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_cameras.id", ondelete="CASCADE"), nullable=False
    )
    calibration_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_calibrations.id", ondelete="RESTRICT"), nullable=False
    )
    calibration_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    calibration_snapshot_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    configuration_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    configuration_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    pixel_sigma_px: Mapped[float] = mapped_column(Float, nullable=False)
    depth_sigma_m: Mapped[float] = mapped_column(Float, nullable=False)
    max_observation_age_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    created_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        onupdate=lambda: datetime.now(UTC),
    )


class CrystalRoboticsJob(WorkspaceScoped, Base):
    """Simulation-only localization, pose benchmark, or picking workflow job."""

    __tablename__ = "crystal_robotics_jobs"
    __table_args__ = (
        CheckConstraint(
            "task IN ('object_localization', 'pose_benchmark', 'simulation_pick')",
            name="ck_crystal_robotics_jobs_task",
        ),
        CheckConstraint(
            "status IN ('queued', 'claimed', 'observing', 'estimating_pose', "
            "'planning', 'executing', "
            "'verifying', 'cancel_requested', 'cancelled', 'succeeded', 'completed', 'failed')",
            name="ck_crystal_robotics_jobs_status",
        ),
        Index("ix_crystal_robotics_jobs_workspace_created", "workspace_id", "created_at"),
        Index("ix_crystal_robotics_jobs_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    configuration_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("crystal_robotics_configurations.id", ondelete="CASCADE"),
        nullable=False,
    )
    configuration_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    task: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="queued", server_default="queued"
    )
    simulation_frame_id: Mapped[str] = mapped_column(String(128), nullable=False)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    evidence_json: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
    created_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class CrystalRoboticsResult(WorkspaceScoped, Base):
    """One immutable typed result for a completed simulation robotics job."""

    __tablename__ = "crystal_robotics_results"
    __table_args__ = (
        UniqueConstraint("job_id", name="uq_crystal_robotics_results_job"),
        CheckConstraint(
            "result_type IN ('object_localization', 'pose_benchmark', 'simulation_pick')",
            name="ck_crystal_robotics_results_type",
        ),
        Index("ix_crystal_robotics_results_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_robotics_jobs.id", ondelete="CASCADE"), nullable=False
    )
    result_type: Mapped[str] = mapped_column(String(32), nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
