"""Prometheus metric definitions for the FastAPI backend."""

from prometheus_client import Counter, Gauge, Histogram

http_requests_total = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "route", "status_code"],
)

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
)

http_exceptions_total = Counter(
    "http_exceptions_total",
    "Total unhandled HTTP exceptions",
    ["method", "route", "exception_type"],
)

frontend_page_views_total = Counter(
    "frontend_page_views_total",
    "Frontend page views received by the API",
    ["route"],
)
frontend_errors_total = Counter(
    "frontend_errors_total",
    "Frontend JavaScript errors received by the API",
    ["kind", "route"],
)
frontend_web_vital_value = Histogram(
    "frontend_web_vital_value",
    "Frontend Web Vital values as reported by the browser",
    ["metric", "rating", "route"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 25, 100, 250, 500, 1000, 2500, 5000),
)

database_pool_checked_out = Gauge(
    "database_pool_checked_out_connections",
    "SQLAlchemy connections currently checked out from the process pool",
    ["role"],
)
database_pool_size = Gauge(
    "database_pool_size",
    "Configured SQLAlchemy pool size (steady-state connections)",
    ["role"],
)
database_pool_overflow = Gauge(
    "database_pool_overflow",
    "Current SQLAlchemy pool overflow connections in use",
    ["role"],
)
database_pool_saturation = Gauge(
    "database_pool_saturation_ratio",
    "Checked-out connections divided by (pool_size + max_overflow)",
    ["role"],
)
database_pool_wait_seconds = Histogram(
    "database_pool_wait_seconds",
    "Observed SQLAlchemy connection checkout wait time",
    ["role"],
    buckets=(0.0005, 0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0),
)
database_pool_timeouts_total = Counter(
    "database_pool_timeouts_total",
    "SQLAlchemy pool checkout timeouts",
    ["role"],
)
database_pool_connection_failures_total = Counter(
    "database_pool_connection_failures_total",
    "SQLAlchemy pool connection acquisition or invalidation failures",
    ["role", "reason"],
)
database_session_duration_seconds = Histogram(
    "database_session_duration_seconds",
    "Async SQLAlchemy session lifetime",
    ["role"],
)
database_query_duration_seconds = Histogram(
    "database_query_duration_seconds",
    "SQLAlchemy cursor execute duration (sync driver)",
    ["role"],
    buckets=(0.0005, 0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)
database_request_query_count = Histogram(
    "database_request_query_count",
    "SQL statements executed during one API request",
    ["role", "route"],
    buckets=(0, 1, 2, 5, 10, 20, 50, 100, 250, 500),
)
database_connection_hold_seconds = Histogram(
    "database_connection_hold_seconds",
    "Time a SQLAlchemy connection remains checked out",
    ["role", "route"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0),
)

# Cache and worker observability
worker_task_queue_delay_seconds = Histogram(
    "worker_task_queue_delay_seconds",
    "Delay between Celery enqueue and task start",
    ["task"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0, 300.0),
)
worker_task_duration_seconds = Histogram(
    "worker_task_duration_seconds",
    "Celery task execution duration",
    ["task", "state"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0, 300.0, 900.0),
)
meeting_analysis_stage_duration_seconds = Histogram(
    "meeting_analysis_stage_duration_seconds",
    "Meeting analysis stage execution duration",
    ["stage", "outcome"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0, 180.0, 360.0),
)
meeting_analysis_tokens_total = Counter(
    "meeting_analysis_tokens_total",
    "Tokens consumed during meeting analysis extraction",
    ["direction"],
)
worker_tasks_total = Counter(
    "worker_tasks_total",
    "Celery tasks completed",
    ["task", "state"],
)
worker_task_retries_total = Counter(
    "worker_task_retries_total",
    "Celery task retries",
    ["task"],
)
worker_queue_depth = Gauge(
    "worker_queue_depth",
    "Approximate messages waiting in a Celery queue",
    ["queue"],
)
crystal_inspection_inference_duration_seconds = Histogram(
    "crystal_inspection_inference_duration_seconds",
    "Standalone Crystal inference latency",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
crystal_inspection_end_to_end_duration_seconds = Histogram(
    "crystal_inspection_end_to_end_duration_seconds",
    "Crystal inspection latency from creation through completion",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300, 900),
)
crystal_inspection_outcomes_total = Counter(
    "crystal_inspection_outcomes_total",
    "Crystal inspection terminal outcomes",
    ["decision", "execution_status"],
)
crystal_inspection_provider_inference_duration_seconds = Histogram(
    "crystal_inspection_provider_inference_duration_seconds",
    "Standalone Crystal inference latency by actual runtime provider",
    ["provider"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
crystal_result_durable_ack_duration_seconds = Histogram(
    "crystal_result_durable_ack_duration_seconds",
    "Time from durable result creation to broker or downstream acknowledgement",
    ["ack_type", "protocol"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300, 900),
)
crystal_industrial_delivery_failures_total = Counter(
    "crystal_industrial_delivery_failures_total",
    "Industrial result publication failures by bounded protocol",
    ["protocol"],
)
crystal_industrial_reconnects_total = Counter(
    "crystal_industrial_reconnects_total",
    "Observed industrial connector reconnections after disconnection",
    ["protocol"],
)
crystal_outbox_backlog = Gauge(
    "crystal_outbox_backlog",
    "Durable Crystal outbox rows awaiting publication or acknowledgement",
    ["outbox"],
)
crystal_outbox_bytes = Gauge(
    "crystal_outbox_bytes",
    "Approximate PostgreSQL row bytes in durable Crystal outboxes",
    ["outbox"],
)
crystal_outbox_oldest_age_seconds = Gauge(
    "crystal_outbox_oldest_age_seconds",
    "Age of the oldest row in each durable Crystal outbox",
    ["outbox"],
)
crystal_runtime_queue_backlog = Gauge(
    "crystal_runtime_queue_backlog",
    "Runtime continuous/trigger frames waiting for inference",
    ["queue"],
)
crystal_runtime_queue_oldest_age_seconds = Gauge(
    "crystal_runtime_queue_oldest_age_seconds",
    "Oldest acquisition age in each runtime frame queue",
    ["queue"],
)
crystal_runtime_spool_backlog = Gauge(
    "crystal_runtime_spool_backlog",
    "Runtime events waiting in durable spools",
)
crystal_runtime_spool_bytes = Gauge(
    "crystal_runtime_spool_bytes",
    "Bytes waiting in runtime durable spools",
)
crystal_runtime_spool_oldest_age_seconds = Gauge(
    "crystal_runtime_spool_oldest_age_seconds",
    "Oldest event age in runtime durable spools",
)
crystal_runtime_reconnects_total = Counter(
    "crystal_runtime_reconnects_total",
    "Successful runtime acquisition reconnects",
)
crystal_runtime_delivery_failures_total = Counter(
    "crystal_runtime_delivery_failures_total",
    "Runtime control-plane publication failures",
)
crystal_runtime_actual_provider = Gauge(
    "crystal_runtime_actual_provider",
    "Actual inference providers observed in runtime heartbeats",
    ["provider"],
)

# Provider and protocol values come from runtime/device contracts. Unknown or
# unrecognized values are deliberately collapsed instead of becoming labels.
_CRYSTAL_PROVIDER_LABELS = frozenset(
    {"mock", "onnx", "onnx-cpu", "onnx-gpu", "onnx-gpu-cpu-fallback", "unknown"}
)
_CRYSTAL_PROTOCOL_LABELS = frozenset({"mqtt", "opcua", "webhook", "unknown"})


def crystal_provider_label(value: object) -> str:
    provider = str(value or "unknown")
    return provider if provider in _CRYSTAL_PROVIDER_LABELS else "unknown"


def crystal_provider_labels() -> frozenset[str]:
    return _CRYSTAL_PROVIDER_LABELS


def crystal_protocol_label(value: object) -> str:
    protocol = str(value or "unknown")
    return protocol if protocol in _CRYSTAL_PROTOCOL_LABELS else "unknown"


_CRYSTAL_OUTBOX_LABELS = frozenset({"inspection", "training", "industrial", "unknown"})


def observe_crystal_outbox_snapshot(
    outbox: str, *, backlog: float, bytes: float, oldest_age_seconds: float
) -> None:
    """Set one bounded durable-outbox snapshot."""
    store = outbox if outbox in _CRYSTAL_OUTBOX_LABELS else "unknown"
    crystal_outbox_backlog.labels(outbox=store).set(max(0.0, float(backlog)))
    crystal_outbox_bytes.labels(outbox=store).set(max(0.0, float(bytes)))
    crystal_outbox_oldest_age_seconds.labels(outbox=store).set(
        max(0.0, float(oldest_age_seconds))
    )


crystal_camera_frames_acquired_total = Counter(
    "crystal_camera_frames_acquired_total",
    "Camera frames acquired, based on cumulative runtime deltas",
)
crystal_camera_frames_inferred_total = Counter(
    "crystal_camera_frames_inferred_total",
    "Camera frames inferred, based on cumulative runtime deltas",
)
crystal_camera_frames_dropped_total = Counter(
    "crystal_camera_frames_dropped_total",
    "Continuous camera frames dropped by the bounded-buffer policy",
)
crystal_camera_missed_triggers_total = Counter(
    "crystal_camera_missed_triggers_total",
    "Triggered inspections missed by the runtime",
)
crystal_camera_trigger_timeouts_total = Counter(
    "crystal_camera_trigger_timeouts_total",
    "Triggered inspections that timed out",
)
crystal_camera_heartbeats_total = Counter(
    "crystal_camera_heartbeats_total",
    "Authenticated camera runtime heartbeats",
)
crystal_camera_events_total = Counter(
    "crystal_camera_events_total",
    "Camera runtime events by ingestion outcome",
    ["status"],
)
crystal_camera_fps_observed = Histogram(
    "crystal_camera_fps_observed",
    "Observed camera acquisition/inference FPS",
    buckets=(1, 5, 10, 15, 30, 60, 120),
)
speech_job_outcomes_total = Counter(
    "speech_job_outcomes_total",
    "Durable speech job outcomes",
    ["outcome"],
)
speech_dispatch_failures_total = Counter(
    "speech_dispatch_failures_total", "Speech job dispatch failures"
)
speech_recovered_jobs_total = Counter(
    "speech_recovered_jobs_total", "Speech jobs redispatched by recovery"
)
speech_exhausted_jobs_total = Counter(
    "speech_exhausted_jobs_total", "Speech jobs with exhausted retry budgets"
)
speech_realtime_factor = Histogram(
    "speech_realtime_factor",
    "Speech processing time divided by decoded audio duration",
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 16, 32),
)
webhook_delivery_failures_total = Counter(
    "webhook_delivery_failures_total",
    "Webhook delivery attempts that did not succeed",
)

# Speech-to-text (no user, transcript, or filename labels).
stt_requests_total = Counter(
    "stt_requests_total",
    "Speech transcription requests",
    ["status"],
)
stt_request_duration_seconds = Histogram(
    "stt_request_duration_seconds",
    "End-to-end speech transcription duration",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
stt_provider_duration_seconds = Histogram(
    "stt_provider_duration_seconds",
    "Speech provider request duration",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
stt_audio_duration_seconds = Histogram(
    "stt_audio_duration_seconds",
    "Validated audio duration per transcription",
    buckets=(0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 45.0, 60.0),
)
stt_audio_size_bytes = Histogram(
    "stt_audio_size_bytes",
    "Uploaded audio size in bytes",
    buckets=(16_384, 65_536, 262_144, 1_048_576, 2_097_152, 5_242_880),
)
stt_active_requests = Gauge(
    "stt_active_requests",
    "Speech transcriptions currently processing",
)
stt_errors_total = Counter(
    "stt_errors_total",
    "Speech transcription errors by application status code",
    ["kind"],
)
