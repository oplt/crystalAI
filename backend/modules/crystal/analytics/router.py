"""HTTP routes for server-side Crystal yield and disposition analytics."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.crystal.analytics import service
from backend.modules.crystal.analytics.schemas import (
    InspectionAnalyticsResponse,
    TrackingAnalyticsResponse,
)
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter(prefix="/analytics", tags=["crystal-analytics"])


@router.get("/summary", response_model=InspectionAnalyticsResponse)
async def get_analytics_summary(  # noqa: PLR0913, PLR0917
    station_id: str | None = Query(default=None, min_length=1, max_length=36),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    timezone: str = Query(default="UTC", min_length=1, max_length=64),
    bucket: Literal["hour", "day"] = Query(default="hour"),
    recent_limit: int = Query(default=5, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> InspectionAnalyticsResponse:
    return await service.get_analytics_summary(
        db,
        user_id=current_user.id,
        station_id=station_id,
        start=start,
        end=end,
        timezone_name=timezone,
        bucket=bucket,
        recent_limit=recent_limit,
    )


@router.get("/tracking-summary", response_model=TrackingAnalyticsResponse)
async def get_tracking_analytics(  # noqa: PLR0913, PLR0917
    station_id: str | None = Query(default=None, min_length=1, max_length=36),
    camera_id: str | None = Query(default=None, min_length=1, max_length=36),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    recent_limit: int = Query(default=100, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> TrackingAnalyticsResponse:
    return await service.get_tracking_analytics(
        db,
        user_id=current_user.id,
        station_id=station_id,
        camera_id=camera_id,
        start=start,
        end=end,
        recent_limit=recent_limit,
    )
