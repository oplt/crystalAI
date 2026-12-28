"""Persistence operations for Crystal inspections and their results."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    CrystalInspectionDispatchOutbox,
    CrystalInspectionResult,
    ExecutionStatus,
    InspectionDecision,
)
from backend.modules.crystal.inspections.schemas import validate_stage_lineage
from backend.modules.crystal.models import CRYSTAL_WORKSPACE_ID
from backend.modules.crystal.repository import workspace_get, workspace_select


def _aggregate_artifacts(stage_results: list[dict]) -> list[dict]:
    artifacts: list[dict] = []
    for stage in stage_results:
        for artifact in stage.get("artifacts") or []:
            if artifact not in artifacts:
                artifacts.append(artifact)
    return artifacts


async def create_inspection(  # noqa: PLR0913
    db: AsyncSession,
    *,
    model_version_id: str,
    idempotency_key: str | None,
    image_storage_key: str,
    image_checksum: str,
    rules_json: list,
    created_by_id: str,
) -> CrystalInspection:
    entity = CrystalInspection(
        model_version_id=model_version_id,
        idempotency_key=idempotency_key,
        image_storage_key=image_storage_key,
        image_checksum=image_checksum,
        rules_json=rules_json,
        created_by_id=created_by_id,
    )
    db.add(entity)
    await db.flush()
    await db.refresh(entity)
    return entity


async def get_inspection(db: AsyncSession, inspection_id: str) -> CrystalInspection | None:
    stmt = (
        workspace_select(CrystalInspection)
        .where(CrystalInspection.id == inspection_id)
        .execution_options(populate_existing=True)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_by_idempotency_key(
    db: AsyncSession, idempotency_key: str
) -> CrystalInspection | None:
    stmt = workspace_select(CrystalInspection).where(
        CrystalInspection.idempotency_key == idempotency_key,
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_inspections(db: AsyncSession, *, limit: int = 100) -> list[CrystalInspection]:
    stmt = (
        workspace_select(CrystalInspection)
        .order_by(CrystalInspection.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def update_inspection_result(  # noqa: PLR0913
    db: AsyncSession,
    inspection: CrystalInspection,
    *,
    execution_status: str,
    decision: str | None = None,
    detections_json: list | None = None,
    rule_outcomes_json: list | None = None,
    inference_ms: float | None = None,
    total_ms: float | None = None,
    error_message: str | None = None,
    error_code: str | None = None,
    completed_at: datetime | None = None,
) -> CrystalInspection:
    inspection.execution_status = execution_status
    if decision is not None:
        inspection.decision = decision
    if detections_json is not None:
        inspection.detections_json = detections_json
    if rule_outcomes_json is not None:
        inspection.rule_outcomes_json = rule_outcomes_json
    if inference_ms is not None:
        inspection.inference_ms = inference_ms
    if total_ms is not None:
        inspection.total_ms = total_ms
    if error_message is not None:
        inspection.error_message = error_message
    if error_code is not None:
        inspection.error_code = error_code
    if completed_at is not None:
        inspection.completed_at = completed_at
    await db.flush()
    await db.refresh(inspection)
    return inspection


class InspectionRepository:
    """Class-based repository used by the inspection execution service."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(  # noqa: PLR0913
        self,
        *,
        model_version_id: str,
        idempotency_key: str | None,
        request_fingerprint: str | None = None,
        image_storage_key: str,
        image_checksum: str,
        original_filename: str,
        image_content_type: str,
        image_size_bytes: int,
        rules_json: list,
        runtime_metadata_json: dict,
        model_storage_key: str,
        model_checksum: str,
        created_by_id: str,
        station_id: str | None = None,
        recipe_version_id: str | None = None,
        deployment_id: str | None = None,
        product_id: str | None = None,
        batch_id: str | None = None,
        industrial_sequence_id: str | None = None,
    ) -> CrystalInspection:
        entity = CrystalInspection(
            model_version_id=model_version_id,
            station_id=station_id,
            recipe_version_id=recipe_version_id,
            deployment_id=deployment_id,
            product_id=product_id,
            batch_id=batch_id,
            industrial_sequence_id=industrial_sequence_id,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            image_storage_key=image_storage_key,
            image_checksum=image_checksum,
            original_filename=original_filename,
            image_content_type=image_content_type,
            image_size_bytes=image_size_bytes,
            rules_json=rules_json,
            runtime_metadata_json=runtime_metadata_json,
            model_storage_key=model_storage_key,
            model_checksum=model_checksum,
            created_by_id=created_by_id,
        )
        self.db.add(entity)
        await self.db.flush()
        await self.db.refresh(entity)
        return entity

    async def get_by_id(self, inspection_id: str) -> CrystalInspection | None:
        return await get_inspection(self.db, inspection_id)

    async def get_for_station(
        self, inspection_id: str, station_id: str
    ) -> CrystalInspection | None:
        statement = (
            workspace_select(CrystalInspection)
            .where(
                CrystalInspection.id == inspection_id, CrystalInspection.station_id == station_id
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(statement)).scalar_one_or_none()

    async def get_by_idempotency_key(self, idempotency_key: str) -> CrystalInspection | None:
        return await get_by_idempotency_key(self.db, idempotency_key)

    async def ensure_dispatch_event(self, inspection_id: str) -> CrystalInspectionDispatchOutbox:
        event = await self.db.scalar(
            workspace_select(CrystalInspectionDispatchOutbox).where(
                CrystalInspectionDispatchOutbox.inspection_id == inspection_id
            )
        )
        if event is None:
            event = CrystalInspectionDispatchOutbox(inspection_id=inspection_id)
            self.db.add(event)
            await self.db.flush()
        return event

    async def requeue_dispatch_event(self, inspection_id: str) -> CrystalInspectionDispatchOutbox:
        event = await self.ensure_dispatch_event(inspection_id)
        if event.status != "pending":
            event.status = "pending"
            event.available_at = datetime.now(UTC)
            event.published_at = None
            event.last_error = None
            await self.db.flush()
        return event

    async def claim_dispatch_events(
        self, *, limit: int = 100, inspection_id: str | None = None
    ) -> list[CrystalInspectionDispatchOutbox]:
        if limit < 1:
            raise ValueError("Dispatch outbox limit must be positive.")
        statement = workspace_select(CrystalInspectionDispatchOutbox).where(
            CrystalInspectionDispatchOutbox.status == "pending",
            CrystalInspectionDispatchOutbox.available_at <= datetime.now(UTC),
        )
        if inspection_id is not None:
            statement = statement.where(
                CrystalInspectionDispatchOutbox.inspection_id == inspection_id
            )
        statement = (
            statement.order_by(
                CrystalInspectionDispatchOutbox.available_at.asc(),
                CrystalInspectionDispatchOutbox.created_at.asc(),
                CrystalInspectionDispatchOutbox.event_id.asc(),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.db.execute(statement)).scalars().all())

    async def mark_dispatch_published(self, event: CrystalInspectionDispatchOutbox) -> None:
        event.status = "published"
        event.attempts = (event.attempts or 0) + 1
        event.published_at = datetime.now(UTC)
        event.last_error = None
        await self.db.flush()

    async def defer_dispatch(
        self, event: CrystalInspectionDispatchOutbox, *, error_type: str
    ) -> None:
        attempts = (event.attempts or 0) + 1
        event.attempts = attempts
        event.available_at = datetime.now(UTC) + timedelta(seconds=min(2**attempts, 300))
        event.last_error = error_type[:128]
        await self.db.flush()

    async def claim(self, inspection_id: str) -> CrystalInspection | None:
        """Atomically claim one queued inspection for execution."""
        stmt = (
            workspace_select(CrystalInspection)
            .where(
                CrystalInspection.id == inspection_id,
                CrystalInspection.execution_status == ExecutionStatus.QUEUED.value,
            )
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        entity = (await self.db.execute(stmt)).scalar_one_or_none()
        if entity is None:
            return None
        now = datetime.now(UTC)
        entity.execution_status = ExecutionStatus.RUNNING.value
        entity.attempt_count = (entity.attempt_count or 0) + 1
        entity.started_at = now
        entity.updated_at = now
        entity.decision = None
        entity.error_code = None
        entity.error_message = None
        await self.db.flush()
        return entity

    async def get_current_attempt(
        self, inspection_id: str, attempt_count: int
    ) -> CrystalInspection | None:
        """Reload and lock the original attempt after rollback expires ORM state."""
        statement = (
            workspace_select(CrystalInspection)
            .where(
                CrystalInspection.id == inspection_id,
                CrystalInspection.execution_status == ExecutionStatus.RUNNING.value,
                CrystalInspection.attempt_count == attempt_count,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(statement)).scalar_one_or_none()

    async def list_recoverable(
        self, *, stale_before: datetime, limit: int = 100
    ) -> list[CrystalInspection]:
        """Return queued work with a stale dispatch or a stale running lease."""
        queued_stale = and_(
            CrystalInspection.execution_status == ExecutionStatus.QUEUED.value,
            func.coalesce(CrystalInspection.updated_at, CrystalInspection.created_at)
            <= stale_before,
        )
        running_stale = and_(
            CrystalInspection.execution_status == ExecutionStatus.RUNNING.value,
            func.coalesce(
                CrystalInspection.started_at,
                CrystalInspection.updated_at,
                CrystalInspection.created_at,
            )
            <= stale_before,
        )
        stmt = (
            workspace_select(CrystalInspection)
            .where(or_(queued_stale, running_stale))
            .order_by(CrystalInspection.created_at.asc(), CrystalInspection.id.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.db.execute(stmt)).scalars().all())

    async def requeue(self, inspection: CrystalInspection, **values) -> CrystalInspection:
        """Make a stale running attempt eligible for another bounded attempt."""
        inspection.execution_status = ExecutionStatus.QUEUED.value
        inspection.decision = None
        inspection.started_at = None
        inspection.completed_at = None
        for key, value in values.items():
            setattr(inspection, key, value)
        inspection.updated_at = datetime.now(UTC)
        await self.db.flush()
        return inspection

    async def get_result(self, inspection_id: str) -> CrystalInspectionResult | None:
        result = await workspace_get(self.db, CrystalInspectionResult, inspection_id)
        if result is not None:
            return result
        # Read results written by the legacy flat representation as well.
        inspection = await get_inspection(self.db, inspection_id)
        if inspection is None or inspection.decision is None:
            return None
        if inspection.execution_status == ExecutionStatus.FAILED.value:
            if inspection.decision != InspectionDecision.ERROR.value:
                return None
        elif inspection.execution_status != ExecutionStatus.COMPLETED.value:
            return None
        return CrystalInspectionResult(
            inspection_id=inspection.id,
            decision=inspection.decision,
            detections_json=inspection.detections_json,
            rule_results_json=inspection.rule_outcomes_json,
            model_version_id=inspection.model_version_id,
            model_checksum=inspection.model_checksum,
            calibration_version_id=None,
            calibration_checksum=None,
            stage_results_json=[],
            lineage_json={},
            inference_latency_ms=inspection.inference_ms,
            end_to_end_latency_ms=inspection.total_ms,
        )

    async def _attempt_is_current(self, inspection: CrystalInspection) -> bool:
        if inspection.execution_status != ExecutionStatus.RUNNING.value:
            return True
        row = (
            await self.db.execute(
                select(
                    CrystalInspection.execution_status,
                    CrystalInspection.attempt_count,
                )
                .where(
                    CrystalInspection.id == inspection.id,
                    CrystalInspection.workspace_id == CRYSTAL_WORKSPACE_ID,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            return False
        current_status, current_attempt = row
        return current_status == ExecutionStatus.RUNNING.value and (
            inspection.attempt_count is None or current_attempt == inspection.attempt_count
        )

    async def save_result(  # noqa: PLR0913
        self,
        *,
        inspection: CrystalInspection | None = None,
        inspection_id: str | None = None,
        decision: str,
        detections_json: list,
        rule_results_json: list,
        inference_latency_ms: float | None = None,
        end_to_end_latency_ms: float | None = None,
        stage_results_json: list | None = None,
        lineage_json: dict | None = None,
        stage_manifest: dict | None = None,
    ) -> CrystalInspectionResult | None:
        if inspection is None:
            if inspection_id is None:
                raise ValueError("An inspection or inspection_id is required.")
            inspection = await get_inspection(self.db, inspection_id)
            if inspection is None:
                raise ValueError("Inspection not found.")
            inspection_id = inspection.id
        else:
            inspection_id = inspection.id
        result = await workspace_get(self.db, CrystalInspectionResult, inspection_id)
        if not await self._attempt_is_current(inspection):
            if result is not None:
                return result
            return None
        attempt_generation = getattr(inspection, "attempt_count", None)
        stage_results, lineage, calibrations = validate_stage_lineage(
            stage_results=stage_results_json if stage_results_json is not None else [],
            lineage=lineage_json if lineage_json is not None else {},
            manifest=stage_manifest,
            attempt_generation=attempt_generation,
            allow_empty=decision == InspectionDecision.ERROR.value,
        )
        if result is None:
            result = CrystalInspectionResult(inspection_id=inspection_id)
            self.db.add(result)
        result.decision = decision
        result.detections_json = detections_json
        result.rule_results_json = rule_results_json
        calibration_id, calibration_checksum = (
            (calibrations[0]["calibration_version_id"], calibrations[0]["calibration_checksum"])
            if len(calibrations) == 1
            else (None, None)
        )
        artifacts = _aggregate_artifacts(stage_results)
        result.model_version_id = inspection.model_version_id
        result.model_checksum = inspection.model_checksum
        result.calibration_version_id = calibration_id
        result.calibration_checksum = calibration_checksum
        result.recipe_version_id = lineage.get("recipe_version_id") or getattr(
            inspection, "recipe_version_id", None
        )
        result.recipe_checksum = lineage.get("recipe_checksum") or (stage_manifest or {}).get(
            "recipe_checksum"
        )
        result.contract_version = lineage.get("contract_version") or (stage_manifest or {}).get(
            "contract_version"
        )
        result.attempt_generation = lineage.get("attempt_generation")
        if result.attempt_generation is None:
            result.attempt_generation = attempt_generation
        result.transforms_json = (
            lineage.get("transforms") or (stage_manifest or {}).get("transforms") or []
        )
        result.calibrations_json = calibrations
        result.artifacts_json = artifacts
        result.stage_results_json = stage_results
        result.lineage_json = lineage
        result.inference_latency_ms = inference_latency_ms
        result.end_to_end_latency_ms = end_to_end_latency_ms
        result.updated_at = datetime.now(UTC)

        inspection.decision = decision
        inspection.detections_json = detections_json
        inspection.rule_outcomes_json = rule_results_json
        inspection.inference_ms = inference_latency_ms
        inspection.total_ms = end_to_end_latency_ms
        await self.db.flush()
        await self.db.refresh(result)
        return result

    async def mark_completed(self, inspection: CrystalInspection, **values) -> CrystalInspection:
        if inspection.execution_status in {
            ExecutionStatus.COMPLETED.value,
            ExecutionStatus.FAILED.value,
        } or not await self._attempt_is_current(inspection):
            return inspection
        inspection.execution_status = ExecutionStatus.COMPLETED.value
        for key, value in values.items():
            setattr(inspection, key, value)
        inspection.completed_at = datetime.now(UTC)
        inspection.updated_at = datetime.now(UTC)
        await self.db.flush()
        return inspection

    async def mark_retry(self, inspection: CrystalInspection, **values) -> CrystalInspection:
        if inspection.execution_status in {
            ExecutionStatus.COMPLETED.value,
            ExecutionStatus.FAILED.value,
        } or not await self._attempt_is_current(inspection):
            return inspection
        inspection.execution_status = ExecutionStatus.QUEUED.value
        inspection.decision = None
        inspection.completed_at = None
        for key, value in values.items():
            setattr(inspection, key, value)
        inspection.updated_at = datetime.now(UTC)
        await self.db.flush()
        return inspection

    async def mark_failed(self, inspection: CrystalInspection, **values) -> CrystalInspection:
        if inspection.execution_status in {
            ExecutionStatus.COMPLETED.value,
            ExecutionStatus.FAILED.value,
        } or not await self._attempt_is_current(inspection):
            return inspection
        inspection.execution_status = ExecutionStatus.FAILED.value
        inspection.decision = InspectionDecision.ERROR.value
        for key, value in values.items():
            setattr(inspection, key, value)
        inspection.completed_at = datetime.now(UTC)
        inspection.updated_at = datetime.now(UTC)
        await self.db.flush()
        return inspection

    async def list_history(
        self,
        *,
        status: str | None = None,
        decision: str | None = None,
        limit: int = 50,
        offset: int = 0,
        cursor_created_at: datetime | None = None,
        cursor_id: str | None = None,
    ) -> tuple[list[CrystalInspection], int, bool]:
        conditions = [CrystalInspection.workspace_id == CRYSTAL_WORKSPACE_ID]
        if status is not None:
            conditions.append(CrystalInspection.execution_status == status)
        if decision is not None:
            conditions.append(CrystalInspection.decision == decision)
        where = and_(*conditions)
        count_stmt = select(func.count()).select_from(CrystalInspection).where(where)
        total = (await self.db.execute(count_stmt)).scalar_one()
        use_cursor = cursor_created_at is not None and cursor_id is not None
        page_conditions = list(conditions)
        if use_cursor:
            page_conditions.append(
                or_(
                    CrystalInspection.created_at < cursor_created_at,
                    and_(
                        CrystalInspection.created_at == cursor_created_at,
                        CrystalInspection.id < cursor_id,
                    ),
                )
            )
        stmt = (
            workspace_select(CrystalInspection)
            .where(and_(*page_conditions))
            .order_by(CrystalInspection.created_at.desc(), CrystalInspection.id.desc())
            .limit(limit + 1 if use_cursor else limit)
        )
        if not use_cursor:
            stmt = stmt.offset(offset)
        rows = list((await self.db.execute(stmt)).scalars().all())
        if use_cursor:
            has_more = len(rows) > limit
            items = rows[:limit]
        else:
            items = rows
            has_more = offset + len(items) < total
        return items, total, has_more
