"""SQLAlchemy models for Crystal inspections and their persisted results."""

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
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, synonym

from backend.core.db.base import Base
from backend.modules.crystal.models import WorkspaceScoped


class ExecutionStatus(StrEnum):
    """Job execution lifecycle states."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class InspectionDecision(StrEnum):
    """Inspection quality decision outcomes."""

    PASS = "PASS"  # noqa: S105 - inspection decision, not a credential
    FAIL = "FAIL"
    REVIEW = "REVIEW"
    ERROR = "ERROR"


class CrystalInspection(WorkspaceScoped, Base):
    """Workspace-scoped inspection record and evidence metadata."""

    __tablename__ = "crystal_inspections"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_crystal_inspections_idempotency"),
        Index("ix_crystal_inspections_execution_status", "execution_status"),
        Index("ix_crystal_inspections_image_storage_key", "image_storage_key"),
        Index("ix_crystal_inspections_evidence_retention", "evidence_deleted_at", "created_at"),
        Index("ix_crystal_inspections_workspace_created_at", "workspace_id", "created_at"),
        Index(
            "ix_crystal_inspections_workspace_station_created_at",
            "workspace_id",
            "station_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    model_version_id: Mapped[str] = mapped_column(String(36), nullable=False)
    station_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    recipe_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    deployment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    product_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    batch_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    industrial_sequence_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    image_storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    image_checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False, default="image")
    image_content_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="application/octet-stream"
    )
    image_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rules_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    runtime_metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    model_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    model_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    evidence_deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Legacy column names remain authoritative in the database. Synonyms expose
    # the newer API vocabulary without requiring a destructive rename.
    execution_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ExecutionStatus.QUEUED.value
    )
    status = synonym("execution_status")
    decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detections_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    rule_outcomes_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    rule_results_json = synonym("rule_outcomes_json")
    inference_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    inference_latency_ms = synonym("inference_ms")
    total_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_to_end_latency_ms = synonym("total_ms")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    result: Mapped["CrystalInspectionResult | None"] = relationship(
        back_populates="inspection",
        uselist=False,
        cascade="all, delete-orphan",
    )


class CrystalInspectionResult(WorkspaceScoped, Base):
    """Persisted inference output for one inspection."""

    __tablename__ = "crystal_inspection_results"

    inspection_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("crystal_inspections.id", ondelete="CASCADE"),
        primary_key=True,
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    detections_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    rule_results_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    model_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    model_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    calibration_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    calibration_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recipe_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    recipe_checksum: Mapped[str | None] = mapped_column(String(256), nullable=True)
    contract_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attempt_generation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    transforms_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    calibrations_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    artifacts_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    stage_results_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    lineage_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    inference_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_to_end_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    inspection: Mapped[CrystalInspection] = relationship(back_populates="result")


class CrystalInspectionDispatchOutbox(WorkspaceScoped, Base):
    """Durable request to publish one queued inspection to the worker broker."""

    __tablename__ = "crystal_inspection_dispatch_outbox"
    __table_args__ = (
        UniqueConstraint("inspection_id", name="uq_crystal_inspection_dispatch_inspection"),
        Index(
            "ix_crystal_inspection_dispatch_available",
            "status",
            "available_at",
        ),
    )

    event_id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    inspection_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("crystal_inspections.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
