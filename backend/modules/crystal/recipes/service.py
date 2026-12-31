import hmac
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.crystal.calibration import service as calibration_service
from backend.modules.crystal.model_registry.models import ModelVersionStatus
from backend.modules.crystal.model_registry.repository import get_version
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.recipes.checksum import (
    CHECKSUM_FORMAT_VERSION,
    recipe_version_checksum,
)
from backend.modules.crystal.recipes.eligibility import validate_recipe_eligibility
from backend.modules.crystal.recipes.models import (
    CrystalDeployment,
    CrystalRecipe,
    CrystalRecipeVersion,
    DeploymentStatus,
    RecipeStatus,
    RecipeVersionStatus,
)
from backend.modules.crystal.recipes.schemas import validate_available_stages
from backend.modules.crystal.repository import workspace_get, workspace_select
from backend.modules.crystal.stations.models import CrystalStation


def _require_available_stages(stages: list) -> None:
    try:
        validate_available_stages(stages)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _resolve_immutable_stage_references(db: AsyncSession, stages: list[dict]) -> list[dict]:
    """Replace client claims with approved artifact and calibration digests."""
    for stage in stages:
        provider = stage["provider"]
        if provider in {"anomaly", "segmentation"}:
            artifact = stage["artifacts"][0]
            version = await get_version(db, artifact["model_version_id"])
            if version is None or version.status != ModelVersionStatus.APPROVED.value:
                raise HTTPException(status_code=409, detail="Stage artifact is not approved.")
            if not hmac.compare_digest(artifact["checksum"], version.checksum):
                raise HTTPException(
                    status_code=409, detail="Stage artifact checksum does not match its record."
                )
            if artifact.get("model_version") not in {None, version.version}:
                raise HTTPException(
                    status_code=409, detail="Stage artifact version does not match its record."
                )
            artifact["checksum"] = version.checksum
            artifact["model_version"] = version.version
            artifact["task"] = provider
        elif provider == "measurement":
            reference = stage["calibration"]
            record = await calibration_service.get_approved_calibration_record(
                db, calibration_id=reference["calibration_version_id"]
            )
            supplied_checksum = reference.get("calibration_checksum")
            if supplied_checksum is not None and not hmac.compare_digest(
                supplied_checksum, record.checksum
            ):
                raise HTTPException(
                    status_code=409, detail="Calibration checksum does not match its record."
                )
            for field in ("station_id", "camera_id", "lens_id"):
                supplied_value = reference.get(field)
                if supplied_value is not None and supplied_value != getattr(record, field):
                    raise HTTPException(
                        status_code=409,
                        detail=f"Calibration {field} does not match its approved record.",
                    )
            stage["calibration"] = {
                key: value
                for key, value in {
                    "calibration_version_id": record.id,
                    "calibration_checksum": record.checksum,
                    "station_id": record.station_id,
                    "camera_id": record.camera_id,
                    "lens_id": record.lens_id,
                }.items()
                if value is not None
            }
    return stages


async def list_recipes(db: AsyncSession, *, user_id: str) -> list[CrystalRecipe]:
    await authorize_crystal_operator(db, user_id)
    stmt = workspace_select(CrystalRecipe).order_by(CrystalRecipe.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


async def create_recipe(
    db: AsyncSession, *, user_id: str, name: str, description: str | None
) -> CrystalRecipe:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = CrystalRecipe(name=name, description=description, created_by_id=user_id)
    db.add(entity)
    try:
        await db.flush()
        await AuditRepository(db).log(
            "crystal.recipe.created",
            user_id=user_id,
            resource_type="crystal_recipe",
            resource_id=entity.id,
        )
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"Recipe '{name}' already exists.") from exc


async def get_recipe(db: AsyncSession, *, user_id: str, recipe_id: str) -> CrystalRecipe:
    await authorize_crystal_operator(db, user_id)
    entity = await workspace_get(db, CrystalRecipe, recipe_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Recipe not found.")
    return entity


async def update_recipe(
    db: AsyncSession, *, user_id: str, recipe_id: str, **changes
) -> CrystalRecipe:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_recipe(db, user_id=user_id, recipe_id=recipe_id)
    for key, value in changes.items():
        if value is not None:
            setattr(entity, key, value)
    await db.flush()
    await AuditRepository(db).log(
        "crystal.recipe.updated",
        user_id=user_id,
        resource_type="crystal_recipe",
        resource_id=recipe_id,
    )
    await db.commit()
    await db.refresh(entity)
    return entity


async def delete_recipe(db: AsyncSession, *, user_id: str, recipe_id: str) -> None:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_recipe(db, user_id=user_id, recipe_id=recipe_id)
    # Check for active deployments that reference this recipe's versions
    active_deployment = await db.scalar(
        workspace_select(CrystalDeployment)
        .join(CrystalRecipeVersion, CrystalDeployment.recipe_version_id == CrystalRecipeVersion.id)
        .where(CrystalRecipeVersion.recipe_id == recipe_id)
        .where(CrystalDeployment.status == DeploymentStatus.ACTIVE.value)
        .limit(1)
    )
    if active_deployment is not None:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete recipe with active deployments. Deactivate the deployment first.",
        )
    await AuditRepository(db).log(
        "crystal.recipe.deleted",
        user_id=user_id,
        resource_type="crystal_recipe",
        resource_id=recipe_id,
    )
    await db.delete(entity)
    await db.commit()


async def list_versions(
    db: AsyncSession, *, user_id: str, recipe_id: str
) -> list[CrystalRecipeVersion]:
    recipe = await get_recipe(db, user_id=user_id, recipe_id=recipe_id)
    stmt = (
        workspace_select(CrystalRecipeVersion)
        .where(CrystalRecipeVersion.recipe_id == recipe.id)
        .order_by(CrystalRecipeVersion.created_at.desc())
    )
    return list((await db.execute(stmt)).scalars().all())


async def create_version(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    recipe_id: str,
    version: str,
    model_version_id: str,
    preprocessing: dict,
    regions: list,
    rules: list,
    timeout_settings: dict,
    evidence_retention: dict,
    stages: list | None = None,
) -> CrystalRecipeVersion:
    await authorize_crystal_operator(db, user_id, editor=True)
    await get_recipe(db, user_id=user_id, recipe_id=recipe_id)
    model_version = await get_version(db, model_version_id)
    if model_version is None:
        raise HTTPException(status_code=404, detail="Model version not found.")
    if model_version.status != ModelVersionStatus.APPROVED.value:
        raise HTTPException(
            status_code=409, detail="Recipe versions require an approved model version."
        )
    try:
        normalized_stages = validate_available_stages(stages or [])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    normalized_stages = await _resolve_immutable_stage_references(db, normalized_stages)
    normalized_rules = [
        rule.model_dump(mode="json") if hasattr(rule, "model_dump") else dict(rule)
        for rule in rules
    ]
    try:
        checksum = recipe_version_checksum(
            model_version_id=model_version_id,
            preprocessing=preprocessing,
            regions=regions,
            rules=normalized_rules,
            timeout=timeout_settings,
            evidence=evidence_retention,
            stages=normalized_stages,
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail="Recipe contains invalid checksum data."
        ) from exc
    entity = CrystalRecipeVersion(
        recipe_id=recipe_id,
        version=version,
        model_version_id=model_version_id,
        preprocessing_json=preprocessing,
        regions_of_interest_json=regions,
        rules_json=normalized_rules,
        timeout_settings_json=timeout_settings,
        evidence_retention_json=evidence_retention,
        stages_json=normalized_stages,
        checksum=checksum,
        checksum_version=CHECKSUM_FORMAT_VERSION,
        created_by_id=user_id,
    )
    # Drafts may be edited while runtime policies are being developed. The
    # publication/eligibility boundary below rejects unsupported settings.
    await validate_recipe_eligibility(db, entity, lock=True, enforce_runtime_policy=False)
    db.add(entity)
    try:
        await db.flush()
        await AuditRepository(db).log(
            "crystal.recipe_version.created",
            user_id=user_id,
            resource_type="crystal_recipe_version",
            resource_id=entity.id,
            metadata={"recipe_id": recipe_id, "version": version},
        )
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail=f"Recipe version '{version}' already exists."
        ) from exc


async def publish_version(
    db: AsyncSession, *, user_id: str, version_id: str
) -> CrystalRecipeVersion:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await db.scalar(
        workspace_select(CrystalRecipeVersion)
        .where(CrystalRecipeVersion.id == version_id)
        .with_for_update()
    )
    if entity is None:
        raise HTTPException(status_code=404, detail="Recipe version not found.")
    _require_available_stages(entity.stages_json or [])
    recipe = await db.scalar(
        workspace_select(CrystalRecipe)
        .where(CrystalRecipe.id == entity.recipe_id)
        .with_for_update()
    )
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found.")
    if recipe.status == RecipeStatus.ARCHIVED.value:
        raise HTTPException(status_code=409, detail="Archived recipes cannot be published.")
    await validate_recipe_eligibility(db, entity, lock=True)
    if entity.status == RecipeVersionStatus.PUBLISHED.value:
        return entity
    entity.status = RecipeVersionStatus.PUBLISHED.value
    entity.published_by_id = user_id
    entity.published_at = datetime.now(UTC)
    recipe.status = RecipeStatus.PUBLISHED.value
    await db.flush()
    await AuditRepository(db).log(
        "crystal.recipe_version.published",
        user_id=user_id,
        resource_type="crystal_recipe_version",
        resource_id=entity.id,
    )
    await db.commit()
    await db.refresh(entity)
    return entity


async def get_version_entity(
    db: AsyncSession, *, user_id: str, version_id: str
) -> CrystalRecipeVersion:
    entity = await workspace_get(db, CrystalRecipeVersion, version_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Recipe version not found.")
    await get_recipe(db, user_id=user_id, recipe_id=entity.recipe_id)
    return entity


async def list_deployments(db: AsyncSession, *, user_id: str) -> list[CrystalDeployment]:
    await authorize_crystal_operator(db, user_id)
    stmt = workspace_select(CrystalDeployment).order_by(CrystalDeployment.activated_at.desc())
    return list((await db.execute(stmt)).scalars().all())


@asynccontextmanager
async def _deployment_transaction(db: AsyncSession):
    try:
        yield
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail="Deployment conflict; refresh and retry."
        ) from exc


async def _lock_station(db: AsyncSession, station_id: str) -> None:
    # Lock a persistent parent even when no active deployment exists yet.
    station = await db.scalar(
        workspace_select(CrystalStation).where(CrystalStation.id == station_id).with_for_update()
    )
    if station is None:
        raise HTTPException(status_code=404, detail="Station not found.")


async def activate_deployment(
    db: AsyncSession, *, user_id: str, station_id: str, recipe_version_id: str
) -> CrystalDeployment:
    async with _deployment_transaction(db):
        await authorize_crystal_operator(db, user_id, editor=True)
        await _lock_station(db, station_id)
        version = await db.scalar(
            workspace_select(CrystalRecipeVersion)
            .where(CrystalRecipeVersion.id == recipe_version_id)
            .with_for_update()
        )
        if version is None or version.status != RecipeVersionStatus.PUBLISHED.value:
            raise HTTPException(
                status_code=409, detail="Only published recipe versions can be activated."
            )
        await validate_recipe_eligibility(db, version, station_id=station_id, lock=True)
        recipe = await db.scalar(
            workspace_select(CrystalRecipe)
            .where(CrystalRecipe.id == version.recipe_id)
            .with_for_update()
        )
        if recipe is None:
            raise HTTPException(status_code=404, detail="Recipe version not found.")
        if recipe.status == RecipeStatus.ARCHIVED.value:
            raise HTTPException(status_code=409, detail="Archived recipes cannot be activated.")

        async with db.begin_nested():
            existing = (
                await db.execute(
                    workspace_select(CrystalDeployment)
                    .where(
                        CrystalDeployment.station_id == station_id,
                        CrystalDeployment.status == DeploymentStatus.ACTIVE.value,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            previous_id = existing.recipe_version_id if existing is not None else None
            if existing is not None:
                existing.status = DeploymentStatus.INACTIVE.value
                existing.rolled_back_at = None
                await db.flush()
            entity = CrystalDeployment(
                station_id=station_id,
                recipe_version_id=recipe_version_id,
                previous_recipe_version_id=previous_id,
                activated_by_id=user_id,
            )
            db.add(entity)
            await db.flush()
        await AuditRepository(db).log(
            "crystal.deployment.activated",
            user_id=user_id,
            resource_type="crystal_deployment",
            resource_id=entity.id,
            metadata={"station_id": station_id, "recipe_version_id": recipe_version_id},
        )
        await db.commit()
        await db.refresh(entity)
        return entity


async def rollback_deployment(
    db: AsyncSession, *, user_id: str, deployment_id: str
) -> CrystalDeployment:
    async with _deployment_transaction(db):
        entity = await workspace_get(db, CrystalDeployment, deployment_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Deployment not found.")
        await authorize_crystal_operator(db, user_id, editor=True)
        await _lock_station(db, entity.station_id)
        # The station lock may have waited for a concurrent activation or rollback.
        await db.refresh(entity)
        if entity.status != DeploymentStatus.ACTIVE.value:
            raise HTTPException(
                status_code=409, detail="Only an active deployment can be rolled back."
            )
        if entity.previous_recipe_version_id is None:
            raise HTTPException(
                status_code=409, detail="No previous recipe version is available to roll back to."
            )
        previous = await db.scalar(
            workspace_select(CrystalRecipeVersion)
            .where(CrystalRecipeVersion.id == entity.previous_recipe_version_id)
            .with_for_update()
        )
        if previous is None:
            raise HTTPException(status_code=409, detail="Previous recipe version is unavailable.")
        if previous.status != RecipeVersionStatus.PUBLISHED.value:
            raise HTTPException(
                status_code=409, detail="Previous recipe version is no longer published."
            )
        previous_recipe = await db.scalar(
            workspace_select(CrystalRecipe)
            .where(CrystalRecipe.id == previous.recipe_id)
            .with_for_update()
        )
        if previous_recipe is None or previous_recipe.status == RecipeStatus.ARCHIVED.value:
            raise HTTPException(
                status_code=409, detail="Previous recipe is archived or unavailable."
            )
        await validate_recipe_eligibility(db, previous, station_id=entity.station_id, lock=True)
        entity.status = DeploymentStatus.ROLLED_BACK.value
        entity.rolled_back_at = datetime.now(UTC)
        await db.flush()
        replacement = CrystalDeployment(
            station_id=entity.station_id,
            recipe_version_id=entity.previous_recipe_version_id,
            previous_recipe_version_id=entity.recipe_version_id,
            status=DeploymentStatus.ACTIVE.value,
            activated_by_id=user_id,
        )
        db.add(replacement)
        await db.flush()
        await AuditRepository(db).log(
            "crystal.deployment.rolled_back",
            user_id=user_id,
            resource_type="crystal_deployment",
            resource_id=replacement.id,
            metadata={"from": entity.recipe_version_id, "to": entity.previous_recipe_version_id},
        )
        await db.commit()
        await db.refresh(replacement)
        return replacement
