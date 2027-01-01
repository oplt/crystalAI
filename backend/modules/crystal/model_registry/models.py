"""SQLAlchemy models for Crystal model registry."""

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
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.db.base import Base
from backend.modules.crystal.models import WorkspaceScoped


class ModelVersionStatus(StrEnum):
    """Lifecycle states for an immutable model version."""

    CONVERTING = "converting"
    CONVERSION_FAILED = "conversion_failed"
    UPLOADED = "uploaded"
    VALIDATING = "validating"
    READY = "ready"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class CrystalModel(WorkspaceScoped, Base):
    """Logical AI model scoped to the shared Crystal workspace."""

    __tablename__ = "crystal_models"
    __table_args__ = (UniqueConstraint("name", name="uq_crystal_models_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False, default="object_detection")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    license_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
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

    versions: Mapped[list["CrystalModelVersion"]] = relationship(
        back_populates="model",
        cascade="all, delete-orphan",
        order_by="CrystalModelVersion.created_at.desc()",
    )


class CrystalModelVersion(WorkspaceScoped, Base):
    """Immutable versioned model artifact belonging to a CrystalModel."""

    __tablename__ = "crystal_model_versions"
    __table_args__ = (
        UniqueConstraint("model_id", "version", name="uq_crystal_model_versions_model_version"),
        Index("ix_crystal_model_versions_model_id", "model_id"),
        Index("ix_crystal_model_versions_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    model_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_models.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    format: Mapped[str] = mapped_column(String(32), nullable=False, default="onnx")
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    conversion_source_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    # Retained trainable checkpoint (independent of the inference artifact).
    # Populated for .pt uploads and training outputs; None for ONNX-only versions.
    checkpoint_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    checkpoint_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checkpoint_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    checkpoint_format: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checkpoint_metadata_json: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    # True for historical ONNX-only versions with no retained checkpoint.
    is_inference_only: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=text("false")
    )
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    provenance_json: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ModelVersionStatus.UPLOADED.value
    )
    validation_error: Mapped[str | None] = mapped_column(Text, nullable=True)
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

    model: Mapped[CrystalModel] = relationship(back_populates="versions")
