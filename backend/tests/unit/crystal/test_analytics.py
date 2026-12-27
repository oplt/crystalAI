"""Focused tests for server-side Crystal yield and disposition analytics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from backend.modules.crystal.analytics import service
from backend.modules.crystal.analytics.schemas import OPERATIONAL_YIELD_METRIC_NAME
from backend.modules.crystal.cameras.schemas import RuntimeEventResult
from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    ExecutionStatus,
    InspectionDecision,
)
from backend.modules.crystal.router import router as crystal_router
from fastapi import HTTPException
from pydantic import ValidationError


def test_operational_yield_metric_core_and_zero_denominator() -> None:
    ratio, pct = service.compute_operational_yield(passed=8, failed=2)
    assert ratio == pytest.approx(0.8)
    assert pct == pytest.approx(80.0)

    ratio_zero, pct_zero = service.compute_operational_yield(passed=0, failed=0)
    assert ratio_zero is None
    assert pct_zero is None


def test_hourly_buckets_preserve_both_fall_back_hours() -> None:
    start = datetime(2026, 10, 25, 0, 0, tzinfo=UTC)
    end = start + timedelta(hours=3)
    rows = [
        {
            "bucket_utc": start + timedelta(hours=offset),
            "passed": 1,
            "failed": 0,
            "review": 0,
            "error": 0,
            "pending": 0,
        }
        for offset in (0, 1, 2)
    ]
    buckets = service._build_buckets(
        raw_rows=rows,
        start_utc=start,
        end_utc=end,
        tz=ZoneInfo("Europe/Brussels"),
        bucket="hour",
    )
    assert [bucket.bucket_start for bucket in buckets] == [
        start,
        start + timedelta(hours=1),
        start + timedelta(hours=2),
    ]
    assert [bucket.passed for bucket in buckets] == [1, 1, 1]
    assert all(bucket.bucket_end - bucket.bucket_start == timedelta(hours=1) for bucket in buckets)


def test_hourly_buckets_skip_nonexistent_spring_hour() -> None:
    start = datetime(2026, 3, 29, 0, 0, tzinfo=UTC)
    end = start + timedelta(hours=3)
    buckets = service._build_buckets(
        raw_rows=[],
        start_utc=start,
        end_utc=end,
        tz=ZoneInfo("Europe/Brussels"),
        bucket="hour",
    )
    assert len(buckets) == 3
    assert [bucket.bucket_start for bucket in buckets] == [
        start,
        start + timedelta(hours=1),
        start + timedelta(hours=2),
    ]


def test_sqlite_naive_created_at_is_interpreted_as_utc() -> None:
    start = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
    rows = [
        {
            "created_at": datetime(2026, 12, 26, 0, 30),
            "execution_status": ExecutionStatus.COMPLETED.value,
            "decision": InspectionDecision.PASS.value,
        }
    ]
    buckets = service._build_buckets(
        raw_rows=rows,
        start_utc=start,
        end_utc=start + timedelta(hours=2),
        tz=ZoneInfo("Europe/Brussels"),
        bucket="hour",
    )
    assert buckets[0].passed == 1
    assert buckets[1].passed == 0


def test_analytics_route_is_registered_on_crystal_router() -> None:
    paths = {route.path for route in crystal_router.routes}
    assert "/analytics/summary" in paths
    assert "/analytics/tracking-summary" in paths


def test_analytics_composite_indexes_declared_on_model() -> None:
    index_names = {index.name for index in CrystalInspection.__table__.indexes}
    assert "ix_crystal_inspections_workspace_created_at" in index_names
    assert "ix_crystal_inspections_workspace_station_created_at" in index_names


@pytest.mark.asyncio
async def test_analytics_summary_known_fixture_counts_and_exclusions(monkeypatch) -> None:
    start = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
    end = start + timedelta(hours=3)
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(
        service.repository, "station_exists_in_workspace", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(
        service.repository,
        "fetch_window_totals",
        AsyncMock(
            return_value={
                "total": 10,
                "completed": 8,
                "passed": 3,
                "failed": 1,
                "review": 2,
                "error": 2,
                "pending": 2,
                "average_inference_ms": 42.5,
            }
        ),
    )
    monkeypatch.setattr(
        service.repository,
        "fetch_bucketed_dispositions",
        AsyncMock(
            return_value=[
                {
                    "created_at": start + timedelta(minutes=10),
                    "execution_status": ExecutionStatus.COMPLETED.value,
                    "decision": InspectionDecision.PASS.value,
                },
                {
                    "created_at": start + timedelta(minutes=20),
                    "execution_status": ExecutionStatus.COMPLETED.value,
                    "decision": InspectionDecision.PASS.value,
                },
                {
                    "created_at": start + timedelta(minutes=30),
                    "execution_status": ExecutionStatus.COMPLETED.value,
                    "decision": InspectionDecision.FAIL.value,
                },
                {
                    "created_at": start + timedelta(hours=1, minutes=5),
                    "execution_status": ExecutionStatus.QUEUED.value,
                    "decision": None,
                },
            ]
        ),
    )
    failed_item = SimpleNamespace(
        id="insp-fail-1",
        model_version_id="mv-1",
        status=ExecutionStatus.COMPLETED.value,
        decision=InspectionDecision.FAIL.value,
        attempt_count=1,
        max_attempts=3,
        error_code=None,
        error_message=None,
        inference_latency_ms=40.0,
        end_to_end_latency_ms=65.0,
        created_at=start + timedelta(minutes=30),
        started_at=start + timedelta(minutes=30),
        completed_at=start + timedelta(minutes=31),
        station_id="st-1",
        recipe_version_id=None,
        deployment_id=None,
        product_id="p-1",
        batch_id=None,
        industrial_sequence_id=None,
        image_storage_key="crystal/inspections/insp-fail-1.png",
        image_checksum="a" * 64,
        original_filename="frame.png",
        image_content_type="image/png",
        image_size_bytes=1024,
        rules_json=[],
        runtime_metadata_json={},
        evidence_deleted_at=None,
        updated_at=start + timedelta(minutes=31),
        created_by_id="user-1",
    )
    monkeypatch.setattr(
        service.repository,
        "fetch_recent_attention",
        AsyncMock(return_value=[failed_item]),
    )

    result = await service.get_analytics_summary(
        SimpleNamespace(),
        user_id="user-1",
        station_id="st-1",
        start=start,
        end=end,
        timezone_name="UTC",
        bucket="hour",
        recent_limit=5,
    )
    assert result.metric_name == OPERATIONAL_YIELD_METRIC_NAME
    assert result.first_pass_yield_supported is False
    assert result.accepted_count == 3
    assert result.rejected_count == 1
    assert result.excluded_review_count == 2
    assert result.excluded_error_count == 2
    assert result.counts.pending == 2
    assert result.operational_yield == pytest.approx(0.75)
    assert result.operational_yield_pct == pytest.approx(75.0)
    assert len(result.series) == 3
    # Hour 0: 2 PASS / (2 PASS + 1 FAIL) = 66.67%
    assert result.series[0].operational_yield_pct == pytest.approx(200.0 / 3.0)
    # Hour 1: only pending job -> operational yield is None (not 0 or 55!)
    assert result.series[1].pending == 1
    assert result.series[1].operational_yield is None
    assert result.series[1].operational_yield_pct is None
    # Hour 2: empty -> None
    assert result.series[2].operational_yield is None
    assert len(result.recent_attention) == 1
    assert result.recent_attention[0].id == "insp-fail-1"


@pytest.mark.asyncio
async def test_analytics_empty_window_returns_null_yield(monkeypatch) -> None:
    start = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=2)
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    monkeypatch.setattr(
        service.repository,
        "fetch_window_totals",
        AsyncMock(
            return_value={
                "total": 0,
                "completed": 0,
                "passed": 0,
                "failed": 0,
                "review": 0,
                "error": 0,
                "pending": 0,
                "average_inference_ms": None,
            }
        ),
    )
    monkeypatch.setattr(
        service.repository, "fetch_bucketed_dispositions", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(service.repository, "fetch_recent_attention", AsyncMock(return_value=[]))

    result = await service.get_analytics_summary(
        SimpleNamespace(),
        user_id="user-1",
        start=start,
        end=end,
        timezone_name="Europe/Istanbul",
        bucket="day",
    )
    assert result.operational_yield is None
    assert result.operational_yield_pct is None
    assert result.average_inference_ms is None
    # 2026-12-26T00:00Z..2026-12-28T00:00Z spans 3 local calendar days in UTC+3.
    assert len(result.series) == 3
    assert result.series[0].bucket_start == datetime(2026, 12, 25, 21, 0, tzinfo=UTC)
    assert all(bucket.operational_yield is None for bucket in result.series)


@pytest.mark.asyncio
async def test_analytics_rejects_invalid_timezone_and_window_and_station(monkeypatch) -> None:
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())

    with pytest.raises(HTTPException) as tz_err:
        await service.get_analytics_summary(
            SimpleNamespace(), user_id="user-1", timezone_name="Mars/Olympus"
        )
    assert tz_err.value.status_code == 422

    now = datetime.now(UTC)
    with pytest.raises(HTTPException) as window_err:
        await service.get_analytics_summary(
            SimpleNamespace(), user_id="user-1", start=now, end=now - timedelta(hours=1)
        )
    assert window_err.value.status_code == 422

    monkeypatch.setattr(
        service.repository, "station_exists_in_workspace", AsyncMock(return_value=False)
    )
    with pytest.raises(HTTPException) as station_err:
        await service.get_analytics_summary(
            SimpleNamespace(), user_id="user-1", station_id="missing-station"
        )
    assert station_err.value.status_code == 404


@pytest.mark.asyncio
async def test_analytics_denies_unauthorized_operator(monkeypatch) -> None:
    monkeypatch.setattr(
        service,
        "authorize_crystal_operator",
        AsyncMock(side_effect=HTTPException(status_code=403, detail="Crystal access denied.")),
    )
    with pytest.raises(HTTPException) as err:
        await service.get_analytics_summary(SimpleNamespace(), user_id="stranger")
    assert err.value.status_code == 403


def test_runtime_tracking_event_contract_rejects_unknown_or_inconsistent_evidence() -> None:
    base = {
        "model_id": "model-1",
        "model_version": "v1",
        "image_width": 100,
        "image_height": 100,
        "tracking_session_id": "session-1",
        "tracking_events": [
            {
                "event_id": "event-1",
                "event_type": "line_crossing",
                "zone_id": "gate",
                "track_id": "camera-1:session-1:4",
                "camera_id": "camera-1",
                "session_id": "session-1",
                "occurred_at": datetime(2026, 12, 26, tzinfo=UTC),
                "x": 50,
                "y": 90,
                "direction": "negative_to_positive",
            }
        ],
    }
    valid = RuntimeEventResult.model_validate(base)
    assert valid.tracking_events[0].event_type == "line_crossing"

    invalid_type = {
        **base,
        "tracking_events": [{**base["tracking_events"][0], "event_type": "cross"}],
    }
    with pytest.raises(ValidationError):
        RuntimeEventResult.model_validate(invalid_type)
    invalid_session = {
        **base,
        "tracking_events": [{**base["tracking_events"][0], "session_id": "another-session"}],
    }
    with pytest.raises(ValidationError, match="session"):
        RuntimeEventResult.model_validate(invalid_session)
    invalid_point = {**base, "tracking_events": [{**base["tracking_events"][0], "x": 101}]}
    with pytest.raises(ValidationError, match="coordinates"):
        RuntimeEventResult.model_validate(invalid_point)
