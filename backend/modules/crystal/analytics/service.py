"""Service logic for server-side Crystal operational yield and disposition analytics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.analytics import repository
from backend.modules.crystal.analytics.schemas import (
    InspectionAnalyticsResponse,
    InspectionDispositionCounts,
    TrackingAnalyticsResponse,
    TrackingEventCount,
    TrackingEventItem,
    YieldBucket,
)
from backend.modules.crystal.inspections.models import ExecutionStatus, InspectionDecision
from backend.modules.crystal.inspections.schemas import inspection_status_response
from backend.modules.crystal.permissions import authorize_crystal_operator

MAX_HOURLY_WINDOW = timedelta(days=14)
MAX_DAILY_WINDOW = timedelta(days=366)
MAX_BUCKETS = 366
MAX_TRACKING_WINDOW = timedelta(days=31)


def compute_operational_yield(*, passed: int, failed: int) -> tuple[float | None, float | None]:
    """Return operational yield = accepted / (accepted + rejected), or None if denominator is 0.

    Reviews, errors, and pending jobs are intentionally excluded from this ratio.
    This is NOT first-pass yield because reinspection identity is not modelled.
    """
    denominator = passed + failed
    if denominator <= 0:
        return None, None
    ratio = passed / denominator
    return ratio, ratio * 100.0


def _resolve_timezone(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail=f"Invalid IANA timezone: {timezone_name!r}"
        ) from exc


def _normalize_utc(value: datetime, tz: ZoneInfo) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=tz).astimezone(UTC)
    return value.astimezone(UTC)


def _floor_local(dt_local: datetime, bucket: Literal["hour", "day"]) -> datetime:
    if bucket == "hour":
        return dt_local.replace(minute=0, second=0, microsecond=0)
    return dt_local.replace(hour=0, minute=0, second=0, microsecond=0)


def _step_delta(bucket: Literal["hour", "day"]) -> timedelta:
    return timedelta(hours=1) if bucket == "hour" else timedelta(days=1)


def _resolve_window(
    *,
    start: datetime | None,
    end: datetime | None,
    tz: ZoneInfo,
    bucket: Literal["hour", "day"],
) -> tuple[datetime, datetime]:
    now_utc = datetime.now(UTC)
    end_utc = _normalize_utc(end, tz) if end is not None else now_utc
    if start is not None:
        start_utc = _normalize_utc(start, tz)
    else:
        default_span = timedelta(hours=24) if bucket == "hour" else timedelta(days=30)
        start_utc = end_utc - default_span
    if end_utc <= start_utc:
        raise HTTPException(status_code=422, detail="window end must be after window start.")
    max_span = MAX_HOURLY_WINDOW if bucket == "hour" else MAX_DAILY_WINDOW
    if end_utc - start_utc > max_span:
        raise HTTPException(
            status_code=422,
            detail=f"Requested window exceeds the maximum allowed span for '{bucket}' buckets.",
        )
    return start_utc, end_utc


def _aggregate_bucket_rows(
    raw_rows: list[dict], tz: ZoneInfo, bucket: Literal["hour", "day"]
) -> dict[datetime, dict[str, int]]:
    buckets_map: dict[datetime, dict[str, int]] = {}
    for row in raw_rows:
        if "bucket_utc" in row:
            bucket_key = row["bucket_utc"]
            bucket_key = (
                bucket_key.replace(tzinfo=UTC)
                if bucket_key.tzinfo is None
                else bucket_key.astimezone(UTC)
            )
            entry = buckets_map.setdefault(
                bucket_key, {"passed": 0, "failed": 0, "review": 0, "error": 0, "pending": 0}
            )
            for key in entry:
                entry[key] += int(row[key])
        elif "bucket_local" in row:
            local_naive = row["bucket_local"]
            if local_naive.tzinfo is not None:
                bucket_key = _floor_local(local_naive.astimezone(tz), bucket).astimezone(UTC)
            else:
                bucket_key = _floor_local(local_naive.replace(tzinfo=tz), bucket).astimezone(UTC)
            entry = buckets_map.setdefault(
                bucket_key, {"passed": 0, "failed": 0, "review": 0, "error": 0, "pending": 0}
            )
            for key in entry:
                entry[key] += int(row[key])
        else:
            local_dt = _floor_local(_sqlite_created_at_utc(row).astimezone(tz), bucket)
            bucket_key = local_dt.astimezone(UTC)
            entry = buckets_map.setdefault(
                bucket_key, {"passed": 0, "failed": 0, "review": 0, "error": 0, "pending": 0}
            )
            entry[_sqlite_disposition(row)] += 1
    return buckets_map


def _sqlite_created_at_utc(row: dict) -> datetime:
    created_at = row["created_at"]
    return (
        created_at.replace(tzinfo=UTC) if created_at.tzinfo is None else created_at.astimezone(UTC)
    )


def _sqlite_disposition(row: dict) -> str:
    status = row["execution_status"]
    decision = row["decision"]
    if status == ExecutionStatus.COMPLETED.value:
        if decision == InspectionDecision.PASS:
            return "passed"
        if decision == InspectionDecision.FAIL:
            return "failed"
        if decision == InspectionDecision.REVIEW:
            return "review"
        if decision == InspectionDecision.ERROR:
            return "error"
    if status == ExecutionStatus.FAILED.value:
        return "error"
    return "pending"


def _build_buckets(
    *,
    raw_rows: list[dict],
    start_utc: datetime,
    end_utc: datetime,
    tz: ZoneInfo,
    bucket: Literal["hour", "day"],
) -> list[YieldBucket]:
    step = _step_delta(bucket)
    buckets_map = _aggregate_bucket_rows(raw_rows, tz, bucket)
    series: list[YieldBucket] = []
    cursor = _floor_local(start_utc.astimezone(tz), bucket)
    if bucket == "hour":
        cursor = cursor.astimezone(UTC)
    end_bound = end_utc if bucket == "hour" else end_utc.astimezone(tz)
    while cursor < end_bound and len(series) < MAX_BUCKETS:
        next_cursor = cursor + step
        key = cursor.astimezone(UTC)
        counts = buckets_map.get(
            key, {"passed": 0, "failed": 0, "review": 0, "error": 0, "pending": 0}
        )
        yield_ratio, yield_pct = compute_operational_yield(
            passed=counts["passed"], failed=counts["failed"]
        )
        series.append(
            YieldBucket(
                bucket_start=key,
                bucket_end=next_cursor.astimezone(UTC),
                passed=counts["passed"],
                failed=counts["failed"],
                review=counts["review"],
                error=counts["error"],
                pending=counts["pending"],
                operational_yield=yield_ratio,
                operational_yield_pct=yield_pct,
            )
        )
        cursor = next_cursor
    return series


async def get_analytics_summary(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    timezone_name: str = "UTC",
    bucket: Literal["hour", "day"] = "hour",
    recent_limit: int = 5,
) -> InspectionAnalyticsResponse:
    """Authorize caller and compute bounded server-side inspection yield analytics."""
    await authorize_crystal_operator(db, user_id)
    tz = _resolve_timezone(timezone_name)
    start_utc, end_utc = _resolve_window(start=start, end=end, tz=tz, bucket=bucket)
    if station_id is not None and not await repository.station_exists_in_workspace(db, station_id):
        raise HTTPException(status_code=404, detail="Station not found.")

    totals = await repository.fetch_window_totals(
        db,
        window_start_utc=start_utc,
        window_end_utc=end_utc,
        station_id=station_id,
    )
    raw_buckets = await repository.fetch_bucketed_dispositions(
        db,
        window_start_utc=start_utc,
        window_end_utc=end_utc,
        station_id=station_id,
        timezone_name=timezone_name,
        bucket=bucket,
    )
    recent_entities = await repository.fetch_recent_attention(
        db,
        window_start_utc=start_utc,
        window_end_utc=end_utc,
        station_id=station_id,
        limit=recent_limit,
    )

    counts = InspectionDispositionCounts(
        total=int(totals["total"] or 0),
        completed=int(totals["completed"] or 0),
        passed=int(totals["passed"] or 0),
        failed=int(totals["failed"] or 0),
        review=int(totals["review"] or 0),
        error=int(totals["error"] or 0),
        pending=int(totals["pending"] or 0),
    )
    yield_ratio, yield_pct = compute_operational_yield(passed=counts.passed, failed=counts.failed)
    series = _build_buckets(
        raw_rows=raw_buckets,
        start_utc=start_utc,
        end_utc=end_utc,
        tz=tz,
        bucket=bucket,
    )

    return InspectionAnalyticsResponse(
        window_start=start_utc,
        window_end=end_utc,
        timezone=timezone_name,
        bucket=bucket,
        station_id=station_id,
        counts=counts,
        accepted_count=counts.passed,
        rejected_count=counts.failed,
        excluded_review_count=counts.review,
        excluded_error_count=counts.error,
        operational_yield=yield_ratio,
        operational_yield_pct=yield_pct,
        average_inference_ms=(
            float(totals["average_inference_ms"])
            if totals["average_inference_ms"] is not None
            else None
        ),
        series=series,
        recent_attention=[inspection_status_response(item) for item in recent_entities],
    )


async def get_tracking_analytics(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None = None,
    camera_id: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    recent_limit: int = 100,
) -> TrackingAnalyticsResponse:
    """Authorize and return bounded single-camera tracking analytics."""
    await authorize_crystal_operator(db, user_id)
    end_utc = end.astimezone(UTC) if end is not None and end.tzinfo else end
    start_utc = start.astimezone(UTC) if start is not None and start.tzinfo else start
    end_utc = end_utc or datetime.now(UTC)
    start_utc = start_utc or end_utc - timedelta(hours=24)
    if end_utc.tzinfo is None:
        end_utc = end_utc.replace(tzinfo=UTC)
    if start_utc.tzinfo is None:
        start_utc = start_utc.replace(tzinfo=UTC)
    if end_utc <= start_utc:
        raise HTTPException(status_code=422, detail="window end must be after window start.")
    if end_utc - start_utc > MAX_TRACKING_WINDOW:
        raise HTTPException(status_code=422, detail="Tracking analytics window exceeds 31 days.")
    if station_id is not None and not await repository.station_exists_in_workspace(db, station_id):
        raise HTTPException(status_code=404, detail="Station not found.")
    if camera_id is not None and not await repository.camera_exists_in_workspace(
        db, camera_id, station_id
    ):
        raise HTTPException(status_code=404, detail="Camera not found.")

    counts = await repository.fetch_tracking_counts(
        db,
        window_start_utc=start_utc,
        window_end_utc=end_utc,
        station_id=station_id,
        camera_id=camera_id,
    )
    recent = await repository.fetch_recent_tracking_events(
        db,
        window_start_utc=start_utc,
        window_end_utc=end_utc,
        station_id=station_id,
        camera_id=camera_id,
        limit=recent_limit,
    )
    return TrackingAnalyticsResponse(
        window_start=start_utc,
        window_end=end_utc,
        station_id=station_id,
        camera_id=camera_id,
        total_events=sum(item["count"] for item in counts),
        counts=[TrackingEventCount.model_validate(item) for item in counts],
        recent_events=[TrackingEventItem.model_validate(item) for item in recent],
    )
