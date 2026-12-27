"""Crystal durable-outbox metrics using the existing Prometheus registry."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from backend.core.observability import prometheus_metrics
from backend.modules.crystal.models import CRYSTAL_WORKSPACE_ID

# The queries intentionally use fixed table names and bounded status sets. The
# whole-row size includes payload_json where present and remains meaningful for
# the reference-only inspection dispatch outbox.
_OUTBOX_QUERIES = (
    (
        "inspection",
        "crystal_inspection_dispatch_outbox",
        "('pending', 'failed')",
    ),
    (
        "training",
        "crystal_training_outbox",
        "('pending', 'leased')",
    ),
    (
        "industrial",
        "crystal_industrial_deliveries",
        "('pending', 'delivered', 'failed')",
    ),
)

_OUTBOX_SQL = """
SELECT
    count(*) AS backlog,
    COALESCE(sum(pg_column_size({table})), 0) AS bytes,
    COALESCE(max(extract(epoch from (CAST(:now AS timestamptz) - created_at))), 0)
        AS oldest_age_seconds
FROM {table}
WHERE workspace_id = :workspace
  AND status IN {statuses}
"""


async def collect_outbox_metrics(db: Any, *, now: datetime | None = None) -> None:
    """Refresh backlog, row-byte and oldest-age gauges from durable storage."""
    moment = now or datetime.now(UTC)
    for store, table, statuses in _OUTBOX_QUERIES:
        statement = text(_OUTBOX_SQL.format(table=table, statuses=statuses))
        row = (
            (
                await db.execute(
                    statement,
                    {"now": moment, "workspace": CRYSTAL_WORKSPACE_ID},
                )
            )
            .mappings()
            .one()
        )
        prometheus_metrics.observe_crystal_outbox_snapshot(
            store,
            backlog=row["backlog"],
            bytes=row["bytes"],
            oldest_age_seconds=row["oldest_age_seconds"],
        )


async def collect_outbox_metrics_from_session() -> None:
    """Collect outbox gauges with a request-scoped database session."""
    from backend.core.db.session import SessionLocal  # noqa: PLC0415

    async with SessionLocal() as db:
        await collect_outbox_metrics(db)


_RUNTIME_CAMERA_VALUES: dict[str, dict[str, Any]] = {}
_RUNTIME_METRICS_LOCK = threading.Lock()
_RUNTIME_COUNTER_FIELDS = {
    "reconnects": "crystal_runtime_reconnects_total",
    "delivery_failures": "crystal_runtime_delivery_failures_total",
}


def _metric_number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def _metric_delta(previous: dict[str, Any], current: dict[str, Any], key: str) -> float:
    old_value = _metric_number(previous.get(key, 0))
    new_value = _metric_number(current.get(key, 0))
    if new_value < old_value:
        return new_value
    return max(0.0, new_value - old_value)


def _refresh_runtime_gauges_locked() -> None:
    values = list(_RUNTIME_CAMERA_VALUES.values())
    for queue in ("continuous", "trigger"):
        backlog = sum(_metric_number(item.get(f"{queue}_queue_backlog", 0)) for item in values)
        oldest = max(
            (_metric_number(item.get(f"{queue}_queue_oldest_age_seconds", 0)) for item in values),
            default=0.0,
        )
        prometheus_metrics.crystal_runtime_queue_backlog.labels(queue=queue).set(backlog)
        prometheus_metrics.crystal_runtime_queue_oldest_age_seconds.labels(queue=queue).set(oldest)
    prometheus_metrics.crystal_runtime_spool_backlog.set(
        sum(_metric_number(item.get("spool_backlog", 0)) for item in values)
    )
    prometheus_metrics.crystal_runtime_spool_bytes.set(
        sum(_metric_number(item.get("spool_bytes", 0)) for item in values)
    )
    prometheus_metrics.crystal_runtime_spool_oldest_age_seconds.set(
        max(
            (_metric_number(item.get("spool_oldest_age_seconds", 0)) for item in values),
            default=0.0,
        )
    )
    providers = {item.get("provider", "unknown") for item in values}
    for provider in prometheus_metrics.crystal_provider_labels():
        prometheus_metrics.crystal_runtime_actual_provider.labels(provider=provider).set(
            1.0 if provider in providers else 0.0
        )


def observe_runtime_health(
    camera_id: str, current: dict[str, Any], previous: dict[str, Any]
) -> None:
    """Aggregate runtime signals internally without exporting camera identity."""
    normalized = dict(current)
    normalized["provider"] = prometheus_metrics.crystal_provider_label(current.get("provider"))
    with _RUNTIME_METRICS_LOCK:
        _RUNTIME_CAMERA_VALUES[str(camera_id)] = normalized
        for field, metric_name in _RUNTIME_COUNTER_FIELDS.items():
            delta = _metric_delta(previous, current, field)
            if delta:
                getattr(prometheus_metrics, metric_name).inc(delta)
        _refresh_runtime_gauges_locked()


def forget_runtime_health(camera_id: str) -> None:
    """Remove a deleted camera from aggregate gauges without using its ID as a label."""
    with _RUNTIME_METRICS_LOCK:
        _RUNTIME_CAMERA_VALUES.pop(str(camera_id), None)
        _refresh_runtime_gauges_locked()


__all__ = [
    "collect_outbox_metrics",
    "collect_outbox_metrics_from_session",
    "forget_runtime_health",
    "observe_runtime_health",
]
