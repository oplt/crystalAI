from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base
from backend.modules.crystal.models import WorkspaceScoped


class TrainingStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    WAITING_IMPORT = "waiting_import"


class CrystalTrainingJob(WorkspaceScoped, Base):
    __tablename__ = "crystal_training_jobs"
    __table_args__ = (
        Index("ix_crystal_training_jobs_dataset_version_id", "dataset_version_id"),
        Index("ix_crystal_training_jobs_status", "status"),
        UniqueConstraint(
            "workspace_id",
            "created_by_id",
            "idempotency_key",
            name="uq_crystal_training_workspace_user_idempotency",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    dataset_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_dataset_versions.id", ondelete="RESTRICT"), nullable=False
    )
    model_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crystal_models.id", ondelete="SET NULL"), nullable=True
    )
    model_version_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crystal_model_versions.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="local")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=TrainingStatus.QUEUED.value
    )
    config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    current_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_epochs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    metrics_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    logs_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    export_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    export_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    portable_export_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(nullable=False, default=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    provider_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=1800)
    max_items: Mapped[int] = mapped_column(Integer, nullable=False, default=10000)
    dataset_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dataset_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    evaluation_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    dependency_versions_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    created_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CrystalTrainingOutbox(WorkspaceScoped, Base):
    __tablename__ = "crystal_training_outbox"
    __table_args__ = (
        Index("ix_crystal_training_outbox_status_available", "status", "available_at"),
        Index("ix_crystal_training_outbox_job_id", "job_id"),
    )

    event_id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_training_jobs.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


# Fields remain dormant until training is enabled.
