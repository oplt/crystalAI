from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base


class DatasetVersionStatus(StrEnum):
    DRAFT = "draft"
    VALIDATING = "validating"
    VALIDATED = "validated"
    PUBLISHED = "published"
    REJECTED = "rejected"


class CrystalDataset(Base):
    __tablename__ = "crystal_datasets"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_crystal_datasets_project_name"),
        Index("ix_crystal_datasets_project_id", "project_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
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


class CrystalDatasetClass(Base):
    __tablename__ = "crystal_dataset_classes"
    __table_args__ = (
        UniqueConstraint("dataset_id", "name", name="uq_crystal_dataset_classes_name"),
        UniqueConstraint("dataset_id", "class_id", name="uq_crystal_dataset_classes_id"),
        Index("ix_crystal_dataset_classes_dataset_id", "dataset_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    dataset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_datasets.id", ondelete="CASCADE"), nullable=False
    )
    class_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    color: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class CrystalDatasetItem(Base):
    __tablename__ = "crystal_dataset_items"
    __table_args__ = (
        UniqueConstraint("dataset_id", "checksum", name="uq_crystal_dataset_items_checksum"),
        Index("ix_crystal_dataset_items_dataset_id", "dataset_id"),
        Index("ix_crystal_dataset_items_sequence_key", "sequence_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    dataset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_datasets.id", ondelete="CASCADE"), nullable=False
    )
    inspection_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sequence_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    split: Mapped[str | None] = mapped_column(String(16), nullable=True)
    annotations_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    annotation_format: Mapped[str] = mapped_column(String(32), nullable=False, default="yolo")
    created_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class CrystalDatasetVersion(Base):
    __tablename__ = "crystal_dataset_versions"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version", name="uq_crystal_dataset_versions_version"),
        Index("ix_crystal_dataset_versions_dataset_id", "dataset_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    dataset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_datasets.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DatasetVersionStatus.DRAFT.value
    )
    manifest_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    validation_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    train_count: Mapped[int] = mapped_column(nullable=False, default=0)
    validation_count: Mapped[int] = mapped_column(nullable=False, default=0)
    test_count: Mapped[int] = mapped_column(nullable=False, default=0)
    created_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    published_by_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
