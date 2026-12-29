"""Server-side SQL aggregation queries for Crystal inspection analytics."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.analytics.models import CrystalTrackingEvent
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    ExecutionStatus,
    InspectionDecision,
)
from backend.modules.crystal.repository import workspace_select
from backend.modules.crystal.stations.models import CrystalStation


async def station_exists_in_workspace(db: AsyncSession, station_id: str) -> bool:
    stmt = workspace_select(CrystalStation).where(CrystalStation.id == station_id)
    return (await db.scalar(select(stmt.exists()))) is True


async def camera_exists_in_workspace(
    db: AsyncSession, camera_id: str, station_id: str | None
) -> bool:
    statement = workspace_select(CrystalCamera).where(CrystalCamera.id == camera_id)
    if station_id is not None:
        statement = statement.where(CrystalCamera.station_id == station_id)
    return await db.scalar(select(statement.exists())) is True


def _tracking_filters(
    *,
    window_start_utc: datetime,
    window_end_utc: datetime,
    station_id: str | None,
    camera_id: str | None,
) -> list:
    clauses = [
        CrystalTrackingEvent.occurred_at >= window_start_utc,
        CrystalTrackingEvent.occurred_at < window_end_utc,
    ]
    if station_id is not None:
        clauses.append(CrystalTrackingEvent.station_id == station_id)
    if camera_id is not None:
        clauses.append(CrystalTrackingEvent.camera_id == camera_id)
    return clauses


async def fetch_tracking_counts(
    db: AsyncSession,
    *,
    window_start_utc: datetime,
    window_end_utc: datetime,
    station_id: str | None,
    camera_id: str | None,
) -> list[dict]:
    filters = _tracking_filters(
        window_start_utc=window_start_utc,
        window_end_utc=window_end_utc,
        station_id=station_id,
        camera_id=camera_id,
    )
    statement = (
        workspace_select(CrystalTrackingEvent)
        .with_only_columns(
            CrystalTrackingEvent.zone_id,
            CrystalTrackingEvent.zone_name,
            CrystalTrackingEvent.event_type,
            func.count(CrystalTrackingEvent.id).label("count"),
        )
        .where(*filters)
        .group_by(
            CrystalTrackingEvent.zone_id,
            CrystalTrackingEvent.zone_name,
            CrystalTrackingEvent.event_type,
        )
        .order_by(CrystalTrackingEvent.zone_name, CrystalTrackingEvent.event_type)
    )
    rows = (await db.execute(statement)).all()
    return [
        {
            "zone_id": row.zone_id,
            "zone_name": row.zone_name,
            "event_type": row.event_type,
            "count": int(row._mapping["count"]),
        }
        for row in rows
    ]


async def fetch_recent_tracking_events(
    db: AsyncSession,
    *,
    window_start_utc: datetime,
    window_end_utc: datetime,
    station_id: str | None,
    camera_id: str | None,
    limit: int,
) -> list[CrystalTrackingEvent]:
    filters = _tracking_filters(
        window_start_utc=window_start_utc,
        window_end_utc=window_end_utc,
        station_id=station_id,
        camera_id=camera_id,
    )
    statement = (
        workspace_select(CrystalTrackingEvent)
        .where(*filters)
        .order_by(CrystalTrackingEvent.occurred_at.desc(), CrystalTrackingEvent.id.desc())
        .limit(limit)
    )
    return list((await db.execute(statement)).scalars().all())


def _window_filters(
    *,
    window_start_utc: datetime,
    window_end_utc: datetime,
    station_id: str | None,
) -> list:
    clauses = [
        CrystalInspection.created_at >= window_start_utc,
        CrystalInspection.created_at < window_end_utc,
    ]
    if station_id is not None:
        clauses.append(CrystalInspection.station_id == station_id)
    return clauses


def _disposition_aggregates():
    completed_expr = CrystalInspection.execution_status == ExecutionStatus.COMPLETED.value
    passed_expr = and_(completed_expr, CrystalInspection.decision == InspectionDecision.PASS.value)
    failed_expr = and_(completed_expr, CrystalInspection.decision == InspectionDecision.FAIL.value)
    review_expr = and_(
        completed_expr, CrystalInspection.decision == InspectionDecision.REVIEW.value
    )
    error_expr = or_(
        CrystalInspection.execution_status == ExecutionStatus.FAILED.value,
        and_(completed_expr, CrystalInspection.decision == InspectionDecision.ERROR.value),
    )
    pending_expr = CrystalInspection.execution_status.in_(
        (ExecutionStatus.QUEUED.value, ExecutionStatus.RUNNING.value)
    )
    return (
        func.count(CrystalInspection.id).label("total"),
        func.coalesce(func.sum(case((completed_expr, 1), else_=0)), 0).label("completed"),
        func.coalesce(func.sum(case((passed_expr, 1), else_=0)), 0).label("passed"),
        func.coalesce(func.sum(case((failed_expr, 1), else_=0)), 0).label("failed"),
        func.coalesce(func.sum(case((review_expr, 1), else_=0)), 0).label("review"),
        func.coalesce(func.sum(case((error_expr, 1), else_=0)), 0).label("error"),
        func.coalesce(func.sum(case((pending_expr, 1), else_=0)), 0).label("pending"),
        func.avg(case((completed_expr, CrystalInspection.inference_ms), else_=None)).label(
            "avg_inference_ms"
        ),
    )


async def fetch_window_totals(
    db: AsyncSession,
    *,
    window_start_utc: datetime,
    window_end_utc: datetime,
    station_id: str | None,
) -> dict[str, int | float | None]:
    filters = _window_filters(
        window_start_utc=window_start_utc,
        window_end_utc=window_end_utc,
        station_id=station_id,
    )
    stmt = (
        workspace_select(CrystalInspection)
        .with_only_columns(*_disposition_aggregates())
        .where(*filters)
    )
    row = (await db.execute(stmt)).one()
    avg_ms = float(row.avg_inference_ms) if row.avg_inference_ms is not None else None
    return {
        "total": int(row.total or 0),
        "completed": int(row.completed or 0),
        "passed": int(row.passed or 0),
        "failed": int(row.failed or 0),
        "review": int(row.review or 0),
        "error": int(row.error or 0),
        "pending": int(row.pending or 0),
        "average_inference_ms": avg_ms,
    }


async def fetch_bucketed_dispositions(
    db: AsyncSession,
    *,
    window_start_utc: datetime,
    window_end_utc: datetime,
    station_id: str | None,
    timezone_name: str,
    bucket: Literal["hour", "day"],
) -> list[dict]:
    """Group disposition counts by timezone-aligned hour/day using SQL on Postgres."""
    filters = _window_filters(
        window_start_utc=window_start_utc,
        window_end_utc=window_end_utc,
        station_id=station_id,
    )
    dialect_name = db.get_bind().dialect.name if db.get_bind() is not None else "postgresql"
    if dialect_name == "postgresql":
        # UTC hourly buckets preserve both occurrences of an hour at fall-back DST.
        bucket_col = (
            func.date_trunc("hour", func.timezone("UTC", CrystalInspection.created_at)).label(
                "bucket_utc"
            )
            if bucket == "hour"
            else func.date_trunc(
                "day", func.timezone(timezone_name, CrystalInspection.created_at)
            ).label("bucket_local")
        )
        stmt = (
            workspace_select(CrystalInspection)
            .with_only_columns(bucket_col, *_disposition_aggregates())
            .where(*filters)
            .group_by(bucket_col)
            .order_by(bucket_col.asc())
        )
        rows = (await db.execute(stmt)).all()
        return [
            {
                "bucket_utc" if bucket == "hour" else "bucket_local": row[0],
                "passed": int(row.passed or 0),
                "failed": int(row.failed or 0),
                "review": int(row.review or 0),
                "error": int(row.error or 0),
                "pending": int(row.pending or 0),
            }
            for row in rows
        ]

    # SQLite fallback for isolated unit tests (projects only the minimal columns).
    stmt = (
        workspace_select(CrystalInspection)
        .with_only_columns(
            CrystalInspection.created_at,
            CrystalInspection.execution_status,
            CrystalInspection.decision,
        )
        .where(*filters)
        .order_by(CrystalInspection.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        {
            "created_at": row.created_at.replace(tzinfo=UTC)
            if row.created_at.tzinfo is None
            else row.created_at.astimezone(UTC),
            "execution_status": row.execution_status,
            "decision": row.decision,
        }
        for row in rows
    ]


async def fetch_recent_attention(
    db: AsyncSession,
    *,
    window_start_utc: datetime,
    window_end_utc: datetime,
    station_id: str | None,
    limit: int,
) -> list[CrystalInspection]:
    """Return bounded recent terminal non-PASS inspections (never pending jobs)."""
    filters = _window_filters(
        window_start_utc=window_start_utc,
        window_end_utc=window_end_utc,
        station_id=station_id,
    )
    attention_expr = or_(
        and_(
            CrystalInspection.execution_status == ExecutionStatus.COMPLETED.value,
            CrystalInspection.decision.in_(
                (
                    InspectionDecision.FAIL.value,
                    InspectionDecision.REVIEW.value,
                    InspectionDecision.ERROR.value,
                )
            ),
        ),
        CrystalInspection.execution_status == ExecutionStatus.FAILED.value,
    )
    stmt = (
        workspace_select(CrystalInspection)
        .where(*filters, attention_expr)
        .order_by(CrystalInspection.created_at.desc(), CrystalInspection.id.desc())
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())
