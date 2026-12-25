from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base


class RecipeStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class RecipeVersionStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"


class DeploymentStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    ROLLED_BACK = "rolled_back"


class CrystalRecipe(Base):
    __tablename__ = "crystal_recipes"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_crystal_recipes_project_name"),
        Index("ix_crystal_recipes_project_id", "project_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=RecipeStatus.DRAFT.value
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


class CrystalRecipeVersion(Base):
    __tablename__ = "crystal_recipe_versions"
    __table_args__ = (
        UniqueConstraint("recipe_id", "version", name="uq_crystal_recipe_versions_recipe_version"),
        Index("ix_crystal_recipe_versions_recipe_id", "recipe_id"),
        Index("ix_crystal_recipe_versions_model_version_id", "model_version_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    recipe_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_recipes.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_model_versions.id", ondelete="RESTRICT"), nullable=False
    )
    preprocessing_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    stages_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    regions_of_interest_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    rules_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    timeout_settings_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    evidence_retention_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=RecipeVersionStatus.DRAFT.value
    )
    checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    created_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    published_by_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CrystalDeployment(Base):
    __tablename__ = "crystal_deployments"
    __table_args__ = (
        UniqueConstraint("station_id", "status", name="uq_crystal_deployments_active_station"),
        Index("ix_crystal_deployments_project_id", "project_id"),
        Index("ix_crystal_deployments_station_id", "station_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    station_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_stations.id", ondelete="CASCADE"), nullable=False
    )
    recipe_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crystal_recipe_versions.id", ondelete="RESTRICT"), nullable=False
    )
    previous_recipe_version_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crystal_recipe_versions.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DeploymentStatus.ACTIVE.value
    )
    activated_by_id: Mapped[str] = mapped_column(String(128), nullable=False)
    activated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
