"""Independent continuous acquisition/inference loops and triggered inspection."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import (
    ActiveRecipe,
    ImageFrame,
    LatencyMetrics,
    PipelineResult,
    RuntimeEvent,
    RuntimeEventResult,
    RuntimeHealth,
)
from crystal_runtime.exceptions import InferenceError, TriggerTimeoutError, VideoEndError
from crystal_runtime.pipeline.executor import SequentialPipeline
from crystal_runtime.pipeline.frame_buffer import (
    BoundedFrameBuffer,
    TriggerFrameBuffer,
)
from crystal_runtime.rules.base import InspectionRuleConfig
from crystal_runtime.rules.evaluator import RuleEvaluator
from crystal_runtime.stage_manifest import manifest_from_recipe
from crystal_runtime.tracking.base import TrackedDetection, Tracker
from crystal_runtime.tracking.zones import ZoneEventProcessor


@dataclass
class _TriggerContext:
    trigger_id: str
    inspection_id: str | None = None
    deadline: float = float("inf")
    event: threading.Event = field(default_factory=threading.Event)
    result: PipelineResult | None = None
    rule_evaluation: Any = None
    error: Exception | None = None
    requested_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    timeout_seconds: float = 5.0
    fresh: bool = False
    frame: ImageFrame | None = None
    completed_at: float | None = None


@dataclass(frozen=True)
class _CompletedTrigger:
    result: PipelineResult | None
    rule_evaluation: Any
    error: Exception | None
    completed_at: float
    inspection_id: str | None


class _PublicationError(RuntimeError):
    """Internal marker preventing a second payload for a failed event id."""

    def __init__(self, cause: Exception) -> None:
        super().__init__(str(cause))
        self.cause = cause


class _AcquiredFrameSource:
    def __init__(self, frame: ImageFrame) -> None:
        self.frame = frame

    def acquire(self) -> ImageFrame:
        return self.frame


def _recipe_generation(recipe: ActiveRecipe) -> str:
    """Return the control-plane generation or a stable legacy fallback token."""
    if recipe.deployment_generation:
        return recipe.deployment_generation
    payload = {
        "deployment_id": recipe.deployment_id,
        "recipe_version_id": recipe.recipe_version_id,
        "recipe_checksum": recipe.checksum,
        "model_version_id": recipe.model_version_id,
        "model_id": recipe.model_id,
        "model_version": recipe.model_version,
        "model_checksum": recipe.model_checksum,
        "content": recipe.model_dump(mode="json", exclude={"deployment_generation"}),
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class ContinuousPipeline:
    """Run acquisition and inference independently with bounded buffering.

    Continuous frames use ``frame_buffer`` and its explicit drop policy. Triggered
    frames use a separate queue and never enter that drop policy. ``start`` launches
    the two workers; ``run_once`` and ``trigger`` provide deterministic synchronous
    paths for tests and small integrations.
    """

    def __init__(
        self,
        config: RuntimeConfig | None = None,
        provider: Any = None,
        source: Any = None,
        *,
        pipeline: Any = None,
        frame_buffer: BoundedFrameBuffer | None = None,
        trigger_buffer: TriggerFrameBuffer | None = None,
        event_publisher: Any = None,
        heartbeat: Any = None,
        recipe_synchronizer: Any = None,
        stage_executor: Any = None,
        rules: list[InspectionRuleConfig | dict[str, Any]] | None = None,
        tracker: Tracker | None = None,
        max_frames: int | None = None,
        provider_factory: Callable[[ActiveRecipe, ModelMetadata], Any] | None = None,
        pipeline_factory: Callable[[RuntimeConfig, Any], Any] | None = None,
    ) -> None:
        self._config = config or RuntimeConfig()
        self._loaded_identity = (
            self._config.model_metadata.model_id,
            self._config.model_metadata.model_version,
        )
        self._recipe_error: Exception | None = None
        if pipeline is None:
            if provider is None or source is None:
                raise ValueError("provider and source are required without a pipeline")
            pipeline = SequentialPipeline(config=self._config, provider=provider)
        if source is None:
            raise ValueError("an acquisition source is required")
        if max_frames is not None and max_frames <= 0:
            raise ValueError("max_frames must be greater than zero")
        self._pipeline = pipeline
        self._provider = provider
        self._provider_factory = provider_factory
        self._pipeline_factory = pipeline_factory
        self._reconciling = False
        self._stop_had_live_workers = False
        self._allow_restart = False
        self._reconcile_thread: threading.Thread | None = None
        self.source = source
        self._rules = [
            rule
            if isinstance(rule, InspectionRuleConfig)
            else InspectionRuleConfig.model_validate(rule)
            for rule in (rules or [])
        ]
        self._buffer = (
            frame_buffer
            if frame_buffer is not None
            else BoundedFrameBuffer(
                capacity=self._config.frame_buffer_capacity,
                policy=self._config.frame_drop_policy,
            )
        )
        self._trigger_buffer = trigger_buffer or TriggerFrameBuffer()
        self.event_publisher = event_publisher
        self._camera_id = (
            getattr(source, "camera_id", None)
            or getattr(event_publisher, "camera_id", None)
            or getattr(self._config, "camera_id", None)
        )
        self.heartbeat = heartbeat
        self.recipe_synchronizer = recipe_synchronizer
        configure_stages = getattr(stage_executor, "configure_runtime", None)
        if callable(configure_stages):
            configure_stages(self._config)
        self._stage_executor = stage_executor
        self._tracking_lock = threading.RLock()
        self._tracking_scope: tuple | None = None
        self._last_tracking_timestamp: float | None = None
        self._tracker: Tracker | None = tracker
        self._tracking_enabled = self._config.tracking_enabled or tracker is not None
        if self._tracking_enabled and self._tracker is None:
            from crystal_runtime.tracking.bytetrack import ByteTrackAdapter

            self._tracker = ByteTrackAdapter()
        self._zone_processor = ZoneEventProcessor(
            self._config.tracking_zones,
            max_tracks=self._config.tracking_max_tracks,
            track_ttl_seconds=self._config.tracking_track_ttl_seconds,
        )
        self._source_generation = getattr(source, "stream_generation", None)
        self.max_frames = max_frames
        self._recipe: ActiveRecipe | None = None
        self.health = RuntimeHealth(status="idle")
        self._health_lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._inference_done_lock = threading.Lock()
        self._inference_workers_remaining = 0
        self._stop_event = threading.Event()
        self._done_event = threading.Event()
        self._acquisition_done = threading.Event()
        self._done_event.set()
        self._threads: list[threading.Thread] = []
        self._frame_number = 0
        self._session_id = uuid4().hex
        self._tracking_generation = 0
        self._processed_tracking_generation = 0
        self._trigger_contexts: dict[int, _TriggerContext] = {}
        self._trigger_ids: dict[str, _TriggerContext] = {}
        self._completed_triggers: OrderedDict[str, _CompletedTrigger] = OrderedDict()
        self._completed_trigger_limit = 128
        self._completed_trigger_retention_seconds = 300.0
        self._desired_generation: str | None = None
        self._applied_generation: str | None = None
        self._started_monotonic = time.monotonic()
        self._sync_slot = threading.BoundedSemaphore(1)
        self._sync_thread: threading.Thread | None = None
        self._sync_context: _TriggerContext | None = None
        self._closed = False
        self._ever_started = False
        self.last_rule_evaluation: Any = None
        if recipe_synchronizer is not None:
            previous = getattr(recipe_synchronizer, "on_recipe", None)

            def receive_recipe(recipe: ActiveRecipe) -> None:
                self.set_recipe(recipe)
                if previous is not None:
                    previous(recipe)

            recipe_synchronizer.on_recipe = receive_recipe

    @property
    def running(self) -> bool:
        return any(thread.is_alive() for thread in self._threads)

    @property
    def active_recipe(self) -> ActiveRecipe | None:
        return self._recipe

    @property
    def frame_buffer(self) -> BoundedFrameBuffer:
        return self._buffer

    @property
    def trigger_buffer(self) -> TriggerFrameBuffer:
        return self._trigger_buffer

    def _update_health(self, **values: Any) -> None:
        with self._health_lock:
            for key, value in values.items():
                setattr(self.health, key, value)
            elapsed = max(time.monotonic() - self._started_monotonic, 0.000001)
            self.health.fps = min(1000.0, self.health.frames_inferred / elapsed)

    def _increment_health(self, field_name: str, **values: Any) -> None:
        with self._health_lock:
            setattr(self.health, field_name, getattr(self.health, field_name) + 1)
            for key, value in values.items():
                setattr(self.health, key, value)
            elapsed = max(time.monotonic() - self._started_monotonic, 0.000001)
            self.health.fps = min(1000.0, self.health.frames_inferred / elapsed)

    def snapshot_health(self) -> RuntimeHealth:
        spool = None
        try:
            continuous_age = self._buffer.oldest_age_seconds()
            trigger_age = self._trigger_buffer.oldest_age_seconds()
            continuous_backlog = self._buffer.qsize
            trigger_backlog = self._trigger_buffer.qsize
            snapshot = getattr(self.event_publisher, "spool_snapshot", None)
            if callable(snapshot):
                spool = snapshot()
        except Exception as exc:
            self._record_error(exc, status="error")
            continuous_age = 0.0
            trigger_age = 0.0
            continuous_backlog = 0
            trigger_backlog = 0
        provider = getattr(self._pipeline, "_provider", None) or self._provider
        provider_name = getattr(provider, "name", None) if provider is not None else None
        if provider_name is None and provider is not None:
            provider_name = provider.__class__.__name__
        reconnect_count = getattr(self.source, "reconnect_count", None)
        with self._health_lock:
            self.health.continuous_queue_backlog = continuous_backlog
            self.health.continuous_queue_oldest_age_seconds = continuous_age
            self.health.trigger_queue_backlog = trigger_backlog
            self.health.trigger_queue_oldest_age_seconds = trigger_age
            if isinstance(spool, Mapping):
                try:
                    self.health.spool_backlog = int(spool.get("backlog", 0))
                    self.health.spool_bytes = int(spool.get("bytes", 0))
                    self.health.spool_oldest_age_seconds = float(
                        spool.get("oldest_age_seconds", 0.0)
                    )
                except Exception as exc:
                    self.health.spool_backlog = 0
                    self.health.spool_bytes = 0
                    self.health.spool_oldest_age_seconds = 0.0
                    self._record_error(exc, status="error")
            if isinstance(reconnect_count, (int, float)) and reconnect_count >= 0:
                self.health.reconnects = int(reconnect_count)
            delivery_failures = getattr(self.event_publisher, "delivery_failures", None)
            if isinstance(delivery_failures, (int, float)) and delivery_failures >= 0:
                self.health.delivery_failures = int(delivery_failures)
            self.health.provider = provider_name
            elapsed = max(time.monotonic() - self._started_monotonic, 0.000001)
            self.health.fps = min(1000.0, self.health.frames_inferred / elapsed)
            return self.health.model_copy(deep=True)

    @staticmethod
    def _safe_error(error: Exception) -> str:
        message = str(error) or type(error).__name__
        # Do not propagate credentials embedded in network URLs through health/events.
        message = re.sub(r"(?<=://)[^/\s@]+@", "***@", message)
        return message[:500]

    def _record_error(self, error: Exception, *, status: str = "error") -> None:
        self._update_health(status=status, last_error=self._safe_error(error))

    def _completed_result(
        self, trigger_id: str, *, inspection_id: str | None = None
    ) -> _CompletedTrigger | None:
        now = time.monotonic()
        with self._state_lock:
            completed = self._completed_triggers.get(trigger_id)
            if completed is None:
                return None
            if inspection_id is not None and completed.inspection_id != inspection_id:
                raise TriggerTimeoutError(
                    "A completed trigger identity cannot be reused for another inspection"
                )
            if now - completed.completed_at > self._completed_trigger_retention_seconds:
                self._completed_triggers.pop(trigger_id, None)
                return None
            self._completed_triggers.move_to_end(trigger_id)
            return completed

    @staticmethod
    def _raise_completed(completed: _CompletedTrigger) -> PipelineResult:
        if completed.error is not None:
            raise completed.error
        if completed.result is None:
            raise TriggerTimeoutError("Triggered inspection returned no result")
        return completed.result

    def _remember_trigger(self, context: _TriggerContext) -> None:
        context.completed_at = time.monotonic()
        completed = _CompletedTrigger(
            result=context.result,
            rule_evaluation=context.rule_evaluation,
            error=context.error,
            completed_at=context.completed_at,
            inspection_id=context.inspection_id,
        )
        with self._state_lock:
            self._completed_triggers[context.trigger_id] = completed
            self._completed_triggers.move_to_end(context.trigger_id)
            while len(self._completed_triggers) > self._completed_trigger_limit:
                self._completed_triggers.popitem(last=False)

    def _set_desired_generation(self, generation: str) -> None:
        self._desired_generation = generation
        self._update_health(desired_deployment_generation=generation)

    def _set_applied_generation(self, generation: str) -> None:
        self._applied_generation = generation
        self._update_health(applied_deployment_generation=generation)

    def _validate_trigger_frame(self, frame: ImageFrame, context: _TriggerContext) -> None:
        expected_camera = self._camera_id
        if expected_camera and frame.camera_id is not None and frame.camera_id != expected_camera:
            raise TriggerTimeoutError("Trigger frame camera identity does not match the runtime")
        acquired = _as_utc(frame.acquired_at)
        started = _as_utc(context.requested_at)
        tolerance = timedelta(seconds=max(0.001, min(context.timeout_seconds, 1.0)))
        window_end = started + timedelta(seconds=context.timeout_seconds)
        if acquired < started - tolerance or acquired > window_end + tolerance:
            raise TriggerTimeoutError(
                "Trigger frame is outside the acquisition window; stale preview was rejected"
            )

    def _prepare_trigger_frame(self, frame: ImageFrame, context: _TriggerContext) -> None:
        self._validate_trigger_frame(frame, context)
        if frame.trigger_id is not None and frame.trigger_id != context.trigger_id:
            raise TriggerTimeoutError("Trigger frame identity does not match the request")
        frame.trigger_id = context.trigger_id
        if self._camera_id and frame.camera_id is None:
            frame.camera_id = self._camera_id
        if frame.acquisition_started_at is None:
            frame.acquisition_started_at = context.requested_at
        if frame.acquisition_ended_at is None:
            frame.acquisition_ended_at = datetime.now(UTC)

    def _reject_trigger(
        self, frame: ImageFrame, context: _TriggerContext, error: TriggerTimeoutError
    ) -> None:
        context.error = error
        self._remember_trigger(context)
        context.event.set()
        self._increment_health("missed_triggers")
        self._record_error(error)
        try:
            self._publish_error(frame, error, frame.frame_number, trigger_context=context)
        except Exception as publish_error:
            self._record_error(publish_error)

    def _register_frame(self, frame: ImageFrame) -> int:
        with self._state_lock:
            self._frame_number += 1
            number = self._frame_number
            frame.frame_number = number
        self._increment_health(
            "frames_acquired",
            last_frame_at=frame.acquired_at,
            status="running",
        )
        return number

    def _take_frame_number(self, frame: ImageFrame) -> int:
        with self._state_lock:
            number = frame.frame_number
            if number <= 0:
                self._frame_number += 1
                number = self._frame_number
            return number

    def _run_pipeline(self, frame: ImageFrame) -> PipelineResult:
        if self._recipe is not None and self._recipe.stages:
            if self._stage_executor is None:
                raise InferenceError("Active recipe stages require a stage executor.")
            return self._stage_executor.run_frame(
                frame, self._recipe, include_rule_candidates=bool(self._rules)
            )
        run_frame = getattr(self._pipeline, "run_frame", None)
        if callable(run_frame):
            return run_frame(frame, include_rule_candidates=bool(self._rules))
        return self._pipeline.run(
            _AcquiredFrameSource(frame), include_rule_candidates=bool(self._rules)
        )

    def _evaluate(self, result: PipelineResult) -> Any:
        if not self._rules:
            return None
        candidates = getattr(result, "rule_detections", None) or result.detections
        evaluation = RuleEvaluator(self._rules).evaluate(candidates)
        self.last_rule_evaluation = evaluation
        return evaluation

    def _publish_result(
        self,
        frame: ImageFrame,
        result: PipelineResult | RuntimeEventResult,
        evaluation: Any,
        frame_number: int,
        *,
        trigger_context: _TriggerContext | None = None,
    ) -> None:
        if self.event_publisher is None:
            return
        recipe = self._recipe
        camera_id = (
            getattr(self.event_publisher, "camera_id", None)
            or (recipe.camera_id if recipe else None)
            or self._camera_id
            or "runtime"
        )
        station_id = getattr(self.event_publisher, "station_id", None) or (
            recipe.station_id if recipe else None
        )
        inspection_id = (
            trigger_context.inspection_id
            if trigger_context is not None
            else getattr(result, "inspection_id", None)
        )
        identity_parts = (
            [camera_id, trigger_context.trigger_id]
            if trigger_context is not None
            else [camera_id, self._session_id, frame_number]
        )
        identity_text = [str(part) for part in identity_parts]
        if all(":" not in part for part in identity_text):
            # Preserve the established event ID for existing collision-safe IDs.
            event_identity = ":".join(identity_text)
        else:
            # A versioned, unambiguous encoding prevents colon-based collisions
            # without changing IDs emitted by older runtime versions.
            event_identity = "v2:" + json.dumps(
                identity_text, ensure_ascii=False, separators=(",", ":")
            )
        event_id = hashlib.sha256(event_identity.encode()).hexdigest()
        kwargs = {
            "frame_number": frame_number,
            "acquired_at": frame.acquired_at,
            "health": self.snapshot_health(),
            "event_id": event_id,
            "rule_evaluation": evaluation,
            "inspection_id": inspection_id,
            "recipe_version_id": recipe.recipe_version_id if recipe else None,
            "model_version_id": recipe.model_version_id if recipe else None,
            "frame": frame,
            "camera_id": camera_id,
            "station_id": station_id,
        }
        publish_result = getattr(self.event_publisher, "publish_result", None)
        if callable(publish_result):
            publish_result(result, **kwargs)
            return
        event = RuntimeEvent.from_pipeline(result, **kwargs)
        self.event_publisher.publish(event)

    def _publish_error(
        self,
        frame: ImageFrame,
        error: Exception,
        frame_number: int,
        *,
        trigger_context: _TriggerContext | None = None,
    ) -> None:
        if self.event_publisher is None:
            return
        metadata = self._config.model_metadata
        result = RuntimeEventResult(
            model_id=metadata.model_id,
            model_version=metadata.model_version,
            image_width=frame.width,
            image_height=frame.height,
            detections=[],
            latency=LatencyMetrics(),
            inspection_id=trigger_context.inspection_id if trigger_context else None,
            error_message=self._safe_error(error),
        )
        try:
            self._publish_result(
                frame,
                result,
                {"decision": "ERROR", "results": []},
                frame_number,
                trigger_context=trigger_context,
            )
        except Exception as publish_error:
            self._record_error(publish_error)

    def _process_frame(
        self,
        frame: ImageFrame,
        *,
        trigger_context: _TriggerContext | None = None,
    ) -> tuple[PipelineResult, Any]:
        frame_number = self._take_frame_number(frame)
        if self._recipe_error is not None:
            raise self._recipe_error
        result = self._run_pipeline(frame)
        if self._recipe_error is not None:
            raise self._recipe_error
        if trigger_context is None:
            self._apply_tracking(result, frame)
        evaluation = self._evaluate(result)
        if trigger_context is not None and time.monotonic() >= trigger_context.deadline:
            error = trigger_context.error
            if not isinstance(error, TriggerTimeoutError):
                error = TriggerTimeoutError(
                    f"Triggered inspection timed out: {trigger_context.trigger_id}"
                )
                self._increment_health("trigger_timeouts")
            trigger_context.error = error
            raise error
        self._increment_health("frames_inferred", status="running")
        try:
            self._publish_result(
                frame, result, evaluation, frame_number, trigger_context=trigger_context
            )
        except Exception as exc:
            raise _PublicationError(exc) from exc
        return result, evaluation

    def _apply_tracking(self, result: PipelineResult, frame: ImageFrame) -> None:
        with self._tracking_lock:
            self._apply_tracking_locked(result, frame)

    def _apply_tracking_locked(self, result: PipelineResult, frame: ImageFrame) -> None:
        if not self._tracking_enabled:
            return
        if (
            frame.source_generation is not None
            and frame.source_generation != self._processed_tracking_generation
        ):
            self._reset_tracking_session()
            self._processed_tracking_generation = frame.source_generation
        timestamp = _as_utc(frame.acquired_at).timestamp()
        recipe = self._recipe
        camera_id = (
            frame.camera_id
            or self._camera_id
            or (recipe.camera_id if recipe is not None else None)
            or "runtime"
        )
        scope = (camera_id, frame.source, result.model_id, result.model_version)
        changed_scope = self._tracking_scope is not None and scope != self._tracking_scope
        delta = (
            timestamp - self._last_tracking_timestamp
            if self._last_tracking_timestamp is not None
            else None
        )
        if changed_scope or (
            delta is not None and abs(delta) > self._config.tracking_max_gap_seconds
        ):
            self._reset_tracking_session()
        elif delta is not None and delta <= 0:
            raise ValueError("Tracking frames must have strictly increasing timestamps.")
        self._tracking_scope = scope
        tracked = self._tracker.update(result.detections, timestamp=timestamp)
        self._last_tracking_timestamp = timestamp
        namespaced: list[TrackedDetection] = []
        detections = []
        for item in tracked:
            track_id = (
                f"{camera_id}:{self._session_id}:{item.local_track_id}"
                if item.local_track_id >= 0
                else None
            )
            detection = item.detection.model_copy(update={"track_id": track_id})
            detections.append(detection)
            namespaced.append(
                TrackedDetection(detection=detection, local_track_id=item.local_track_id)
            )
        result.detections = detections
        result.tracking_session_id = self._session_id
        result.tracking_events = self._zone_processor.update(
            namespaced,
            camera_id=camera_id,
            session_id=self._session_id,
            acquired_at=frame.acquired_at,
        )

    def _reset_tracking_session(self) -> None:
        with self._tracking_lock:
            self._reset_tracking_session_locked()

    def _reset_tracking_session_locked(self) -> None:
        self._tracking_scope = None
        self._last_tracking_timestamp = None
        self._session_id = uuid4().hex
        if self._tracker is not None:
            self._tracker.reset()
        self._zone_processor.reset()

    def _observe_source_generation(self, frame: ImageFrame) -> None:
        generation = getattr(self.source, "stream_generation", None)
        if generation is not None:
            if self._source_generation is not None and generation != self._source_generation:
                self._tracking_generation += 1
            self._source_generation = generation
        frame.source_generation = self._tracking_generation

    def _handle_processing_error(
        self,
        frame: ImageFrame,
        error: Exception,
        *,
        trigger_context: _TriggerContext | None = None,
    ) -> None:
        publication_error = error if isinstance(error, _PublicationError) else None
        actual_error = publication_error.cause if publication_error else error
        self._record_error(actual_error)
        frame_number = frame.frame_number
        if trigger_context is not None:
            trigger_context.error = actual_error
            self._remember_trigger(trigger_context)
            trigger_context.event.set()
        if publication_error is not None:
            # The original event id may already have been ingested. Never replace
            # its payload with a different error event during failure handling.
            return
        self._publish_error(frame, actual_error, frame_number, trigger_context=trigger_context)

    def _fail_fresh_context(
        self, context: _TriggerContext, error: TriggerTimeoutError, *, timeout: bool = False
    ) -> None:
        with self._state_lock:
            if self._trigger_ids.get(context.trigger_id) is context:
                self._trigger_ids.pop(context.trigger_id, None)
        if context.event.is_set():
            return
        context.error = error
        self._remember_trigger(context)
        context.event.set()
        if timeout:
            self._increment_health("trigger_timeouts")
        else:
            self._increment_health("missed_triggers")
        self._record_error(error)

    def _expire_trigger_requests(self) -> None:
        with self._state_lock:
            contexts = [
                context
                for context in self._trigger_ids.values()
                if context.fresh and context.frame is None
            ]
        for context in contexts:
            if time.monotonic() >= context.deadline:
                self._fail_fresh_context(
                    context,
                    TriggerTimeoutError(
                        f"No fresh camera frame arrived for trigger: {context.trigger_id}"
                    ),
                    timeout=True,
                )

    def _route_acquired_frame(self, frame: ImageFrame) -> bool:
        """Route one new frame to a fresh trigger, or return False for preview."""
        with self._state_lock:
            context = next(
                (item for item in self._trigger_ids.values() if item.fresh and item.frame is None),
                None,
            )
            if context is None:
                return False
            error: TriggerTimeoutError | None = None
            if time.monotonic() >= context.deadline:
                error = TriggerTimeoutError(
                    f"No fresh camera frame arrived for trigger: {context.trigger_id}"
                )
            else:
                try:
                    self._prepare_trigger_frame(frame, context)
                except TriggerTimeoutError as exc:
                    error = exc
                else:
                    context.frame = frame
                    self._trigger_contexts[id(frame)] = context
        if error is not None:
            self._fail_fresh_context(context, error, timeout=time.monotonic() >= context.deadline)
            return True
        try:
            remaining = max(0.000001, context.deadline - time.monotonic())
            self._trigger_buffer.put(frame, timeout=remaining, trigger_id=context.trigger_id)
        except Exception as exc:
            with self._state_lock:
                if self._trigger_ids.get(context.trigger_id) is context:
                    self._trigger_ids.pop(context.trigger_id, None)
                self._trigger_contexts.pop(id(frame), None)
            context.frame = None
            wrapped = (
                exc
                if isinstance(exc, TriggerTimeoutError)
                else TriggerTimeoutError(f"Fresh trigger could not be queued: {exc}")
            )
            self._fail_fresh_context(context, wrapped)
        return True

    def _fail_fresh_requests_on_exit(self) -> None:
        with self._state_lock:
            contexts = [
                context
                for context in self._trigger_ids.values()
                if context.fresh and context.frame is None and not context.event.is_set()
            ]
        for context in contexts:
            self._fail_fresh_context(
                context,
                TriggerTimeoutError(
                    f"Acquisition ended before fresh trigger completed: {context.trigger_id}"
                ),
            )

    def _acquisition_loop(self) -> None:
        acquired = 0
        try:
            open_source = getattr(self.source, "open", None)
            if callable(open_source):
                open_source()
        except Exception as exc:
            self._record_error(exc, status="reconnecting")
            reconnect = getattr(self.source, "reconnect", None)
            if not callable(reconnect):
                self._stop_event.set()
                self._acquisition_done.set()
                return
            try:
                reconnect()
            except Exception as reconnect_error:
                self._record_error(reconnect_error)
                self._stop_event.set()
                self._acquisition_done.set()
                return
        try:
            while not self._stop_event.is_set():
                self._expire_trigger_requests()
                if self.max_frames is not None and acquired >= self.max_frames:
                    break
                try:
                    acquire_with_reconnect = getattr(self.source, "acquire_with_reconnect", None)
                    if callable(acquire_with_reconnect):
                        frame = acquire_with_reconnect()
                    else:
                        frame = self.source.acquire()
                    self._observe_source_generation(frame)
                except (VideoEndError, StopIteration):
                    break
                except Exception as exc:
                    if self._stop_event.is_set():
                        break
                    self._record_error(exc, status="reconnecting")
                    reconnect = getattr(self.source, "reconnect", None)
                    if not callable(reconnect):
                        break
                    try:
                        reconnect()
                    except Exception as reconnect_error:
                        self._record_error(reconnect_error)
                        break
                    self._tracking_generation += 1
                    self._source_generation = getattr(self.source, "stream_generation", None)
                    continue
                self._register_frame(frame)
                acquired += 1
                if self._route_acquired_frame(frame):
                    continue
                write = self._buffer.put(frame)
                if write.dropped:
                    self._increment_health("frames_dropped")
                if write.reason == "closed":
                    break
        except Exception as exc:
            if not self._stop_event.is_set():
                self._record_error(exc)
        finally:
            self._fail_fresh_requests_on_exit()
            self._acquisition_done.set()
            # Let the inference worker drain already accepted frames before exit.
            self._stop_event.set()

    def _process_with_context(
        self, frame: ImageFrame, trigger_context: _TriggerContext | None = None
    ) -> None:
        try:
            result, evaluation = self._process_frame(frame, trigger_context=trigger_context)
            if trigger_context is not None:
                trigger_context.result = result
                trigger_context.rule_evaluation = evaluation
                self._remember_trigger(trigger_context)
                trigger_context.event.set()
        except Exception as exc:
            self._handle_processing_error(frame, exc, trigger_context=trigger_context)
            if trigger_context is not None:
                self._remember_trigger(trigger_context)
        finally:
            if trigger_context is not None:
                with self._state_lock:
                    self._trigger_contexts.pop(id(frame), None)
                    if (
                        trigger_context.event.is_set()
                        and self._trigger_ids.get(trigger_context.trigger_id) is trigger_context
                    ):
                        self._trigger_ids.pop(trigger_context.trigger_id, None)

    def _worker_finished(self) -> None:
        with self._inference_done_lock:
            self._inference_workers_remaining -= 1
            finished = self._inference_workers_remaining == 0
        if not finished:
            return
        with self._health_lock:
            if self.health.status not in {"error", "reconnecting"}:
                self.health.status = "stopped"
        self._done_event.set()

    def _inference_loop(self) -> None:
        """Consume only continuous frames, independently of trigger inference."""
        try:
            while True:
                frame = self._buffer.get(timeout=0.05)
                if frame is None:
                    if self._stop_event.is_set() and self._buffer.empty:
                        break
                    continue
                self._process_with_context(frame)
        except Exception as exc:
            self._record_error(exc)
        finally:
            self._worker_finished()

    def _trigger_inference_loop(self) -> None:
        """Consume triggered frames without waiting for continuous inference."""
        try:
            while True:
                frame = self._trigger_buffer.get(timeout=0.05)
                if frame is None:
                    if self._stop_event.is_set() and self._trigger_buffer.empty:
                        break
                    continue
                trigger_context = self._trigger_contexts.get(id(frame))
                if trigger_context is None:
                    # A stopped runtime may have released the pending context while
                    # this worker was blocked. Never treat a trigger as preview.
                    continue
                self._process_with_context(frame, trigger_context)
        except Exception as exc:
            self._record_error(exc)
        finally:
            self._worker_finished()

    def start(self) -> None:
        """Start independent acquisition and inference workers."""
        if self.running:
            return
        if self._ever_started and not self._allow_restart:
            raise RuntimeError("a stopped continuous pipeline cannot be restarted")
        allow_restart = self._allow_restart
        self._allow_restart = False
        if allow_restart:
            self._recipe_error = None
            self._reset_tracking_session()
        self._ever_started = True
        self._closed = False
        self._stop_event.clear()
        self._done_event.clear()
        self._started_monotonic = time.monotonic()
        self._inference_workers_remaining = 2
        self._update_health(status="running", last_error=None)
        # Fetch the initial active recipe before acquiring frames when possible.
        if self.recipe_synchronizer is not None:
            sync_once = getattr(self.recipe_synchronizer, "sync_once", None)
            if callable(sync_once):
                try:
                    sync_once()
                except Exception as exc:
                    self._record_error(exc)
                    raise
        inference = threading.Thread(
            target=self._inference_loop, name="crystal-inference", daemon=True
        )
        trigger_inference = threading.Thread(
            target=self._trigger_inference_loop,
            name="crystal-trigger-inference",
            daemon=True,
        )
        acquisition = threading.Thread(
            target=self._acquisition_loop, name="crystal-acquisition", daemon=True
        )
        self._threads = [inference, trigger_inference, acquisition]
        inference.start()
        trigger_inference.start()
        acquisition.start()
        if self.heartbeat is not None:
            self.heartbeat.start()
        if self.recipe_synchronizer is not None:
            self.recipe_synchronizer.start()

    def wait(self, timeout: float | None = None) -> bool:
        return self._done_event.wait(timeout)

    def run_once(self) -> PipelineResult:
        """Acquire and process one frame synchronously."""
        open_source = getattr(self.source, "open", None)
        if callable(open_source):
            open_source()
        frame = self.source.acquire()
        self._register_frame(frame)
        result, _ = self._process_frame(frame)
        return result

    def _trigger_timeout(self, timeout: float | None) -> float:
        value = self._config.trigger_timeout_seconds if timeout is None else timeout
        if not math.isfinite(value) or value <= 0:
            raise ValueError("trigger timeout must be greater than zero")
        return value

    def request_trigger(
        self,
        *,
        inspection_id: str | None = None,
        timeout: float | None = None,
        trigger_id: str | None = None,
    ) -> str:
        """Request the next newly acquired frame for an in-process product trigger."""
        timeout = self._trigger_timeout(timeout)
        trigger_id = trigger_id or str(uuid4())
        if self._completed_result(trigger_id, inspection_id=inspection_id) is not None:
            return trigger_id
        if self._reconciling or not self._ever_started or self._stop_event.is_set() or self._closed:
            error = TriggerTimeoutError("Runtime is not accepting queued triggers")
            self._increment_health("missed_triggers")
            self._record_error(error)
            raise error
        context = _TriggerContext(
            trigger_id=trigger_id,
            inspection_id=inspection_id,
            deadline=time.monotonic() + timeout,
            timeout_seconds=timeout,
            fresh=True,
        )
        with self._state_lock:
            existing = self._trigger_ids.get(trigger_id)
            if existing is not None:
                if existing.inspection_id != inspection_id:
                    raise TriggerTimeoutError(
                        "A pending trigger identity cannot be reused for another inspection"
                    )
                return trigger_id
            if len(self._trigger_ids) >= self._trigger_buffer.capacity + 1:
                self._increment_health("missed_triggers")
                raise TriggerTimeoutError(
                    "Trigger result capacity is full; collect pending results"
                )
            self._trigger_ids[trigger_id] = context
        self._expire_trigger_requests()
        return trigger_id

    def submit_trigger(
        self,
        frame: ImageFrame,
        *,
        inspection_id: str | None = None,
        timeout: float | None = None,
        trigger_id: str | None = None,
    ) -> str:
        """Queue a triggered frame without applying the continuous drop policy."""
        timeout = self._trigger_timeout(timeout)
        trigger_id = trigger_id or str(uuid4())
        if self._completed_result(trigger_id, inspection_id=inspection_id) is not None:
            return trigger_id
        if self._reconciling or not self._ever_started or self._stop_event.is_set() or self._closed:
            error = TriggerTimeoutError("Runtime is not accepting queued triggers")
            self._increment_health("missed_triggers")
            self._record_error(error)
            raise error
        with self._state_lock:
            existing = self._trigger_ids.get(trigger_id)
            if existing is not None:
                if existing.inspection_id != inspection_id:
                    raise TriggerTimeoutError(
                        "A pending trigger identity cannot be reused for another inspection"
                    )
                return trigger_id
        context = _TriggerContext(
            trigger_id=trigger_id,
            inspection_id=inspection_id,
            deadline=time.monotonic() + timeout,
            timeout_seconds=timeout,
        )
        try:
            self._prepare_trigger_frame(frame, context)
        except TriggerTimeoutError as exc:
            self._reject_trigger(frame, context, exc)
            raise
        with self._state_lock:
            existing = self._trigger_ids.get(trigger_id)
            if existing is not None:
                if existing.inspection_id != inspection_id:
                    raise TriggerTimeoutError(
                        "A pending trigger identity cannot be reused for another inspection"
                    )
                return trigger_id
            if id(frame) in self._trigger_contexts:
                raise TriggerTimeoutError(
                    "A trigger with this identity or frame is already pending"
                )
            if len(self._trigger_ids) >= self._trigger_buffer.capacity + 1:
                self._increment_health("missed_triggers")
                raise TriggerTimeoutError(
                    "Trigger result capacity is full; collect pending results"
                )
            self._register_frame(frame)
            self._trigger_ids[trigger_id] = context
            self._trigger_contexts[id(frame)] = context
        try:
            self._trigger_buffer.put(frame, timeout=timeout, trigger_id=trigger_id)
        except Exception as exc:
            with self._state_lock:
                self._trigger_ids.pop(trigger_id, None)
                self._trigger_contexts.pop(id(frame), None)
            context.error = exc
            context.event.set()
            self._remember_trigger(context)
            self._increment_health("missed_triggers")
            self._record_error(exc)
            if isinstance(exc, TriggerTimeoutError):
                raise
            raise TriggerTimeoutError(f"Trigger could not be queued: {exc}") from exc
        return trigger_id

    def wait_for_trigger(self, trigger_id: str, *, timeout: float | None = None) -> PipelineResult:
        """Wait for a queued trigger and report late completion explicitly."""
        timeout = self._trigger_timeout(timeout)
        completed = self._completed_result(trigger_id)
        if completed is not None:
            return self._raise_completed(completed)
        with self._state_lock:
            context = self._trigger_ids.get(trigger_id)
        if context is None:
            if self._closed or self._stop_event.is_set():
                raise TriggerTimeoutError("Runtime stopped before trigger result was collected")
            raise KeyError(f"Unknown trigger id: {trigger_id}")
        try:
            return self._await_trigger(context, timeout)
        finally:
            if context.event.is_set():
                with self._state_lock:
                    if self._trigger_ids.get(trigger_id) is context:
                        self._trigger_ids.pop(trigger_id, None)

    def _await_trigger(self, context: _TriggerContext, timeout: float) -> PipelineResult:
        if not context.event.wait(timeout):
            error = TriggerTimeoutError(f"Triggered inspection timed out: {context.trigger_id}")
            if context.fresh and context.frame is None:
                self._fail_fresh_context(context, error, timeout=True)
            else:
                # The original acquisition deadline remains authoritative. A short
                # caller wait must not discard a later successful in-flight result.
                self._increment_health("trigger_timeouts")
                self._record_error(error)
            raise error
        if context.error is not None:
            raise context.error
        if context.result is None:
            raise TriggerTimeoutError("Triggered inspection returned no result")
        return context.result

    def _synchronous_trigger(self, frame: ImageFrame, context: _TriggerContext) -> None:
        try:
            self._process_with_context(frame, context)
        finally:
            self._sync_slot.release()

    def trigger(
        self,
        frame: ImageFrame,
        *,
        inspection_id: str | None = None,
        timeout: float | None = None,
        trigger_id: str | None = None,
    ) -> PipelineResult:
        """Process a triggered frame synchronously or through the running workers."""
        timeout = self._trigger_timeout(timeout)
        trigger_id = trigger_id or str(uuid4())
        completed = self._completed_result(trigger_id, inspection_id=inspection_id)
        if completed is not None:
            return self._raise_completed(completed)
        if self._reconciling or self._closed or (self._ever_started and self._stop_event.is_set()):
            raise TriggerTimeoutError("Runtime is not accepting triggered captures")
        if not self.running:
            if not self._sync_slot.acquire(blocking=False):
                self._increment_health("missed_triggers")
                raise TriggerTimeoutError("Triggered capture is busy; product was not accepted")
            context = _TriggerContext(
                trigger_id=trigger_id,
                inspection_id=inspection_id,
                deadline=time.monotonic() + timeout,
                timeout_seconds=timeout,
            )
            try:
                self._prepare_trigger_frame(frame, context)
            except TriggerTimeoutError as exc:
                self._sync_slot.release()
                self._reject_trigger(frame, context, exc)
                raise
            self._sync_context = context
            self._register_frame(frame)
            self._sync_thread = threading.Thread(
                target=self._synchronous_trigger,
                args=(frame, context),
                name="crystal-single-trigger",
                daemon=True,
            )
            self._sync_thread.start()
            return self._await_trigger(context, timeout)
        deadline = time.monotonic() + timeout
        trigger_id = self.submit_trigger(
            frame, inspection_id=inspection_id, timeout=timeout, trigger_id=trigger_id
        )
        remaining = max(0.000001, deadline - time.monotonic())
        return self.wait_for_trigger(trigger_id, timeout=remaining)

    def _metadata_for_recipe(self, recipe: ActiveRecipe) -> ModelMetadata:
        # Preserve which fields were explicitly configured: ONNX uses that
        # metadata to distinguish discovery from operator-supplied dimensions.
        metadata = self._config.model_metadata.model_copy(deep=True)
        values = dict(recipe.model_metadata)
        values.update(recipe.preprocessing)
        if recipe.model_id is not None:
            values["model_id"] = recipe.model_id
        if recipe.model_version is not None:
            values["model_version"] = recipe.model_version
        known_values = {
            key: value for key, value in values.items() if key in ModelMetadata.model_fields
        }
        for key, value in known_values.items():
            setattr(metadata, key, value)
        validated = ModelMetadata.model_validate(metadata.model_dump())
        for key in known_values:
            setattr(metadata, key, getattr(validated, key))
        return metadata

    @staticmethod
    def _validate_replacement_provider(provider: Any, metadata: ModelMetadata) -> None:
        if provider is None or not (
            callable(getattr(provider, "predict", None))
            or callable(getattr(provider, "infer", None))
            or callable(getattr(provider, "predict_image", None))
        ):
            raise InferenceError("Recipe reload returned an invalid inference provider")
        provider_metadata = getattr(provider, "metadata", None) or getattr(
            provider, "_metadata", None
        )
        if isinstance(provider_metadata, dict):
            try:
                provider_metadata = ModelMetadata.model_validate(provider_metadata)
            except Exception as exc:
                raise InferenceError("Reloaded model metadata is invalid") from exc
        if isinstance(provider_metadata, ModelMetadata):
            if provider_metadata.model_dump() != metadata.model_dump():
                raise InferenceError("Reloaded model metadata does not match the recipe")
        elif provider_metadata is not None:
            if (
                getattr(provider_metadata, "model_id", None) != metadata.model_id
                or getattr(provider_metadata, "model_version", None) != metadata.model_version
            ):
                raise InferenceError("Reloaded model identity does not match the recipe metadata")
            for metadata_field in (
                "input_width",
                "input_height",
                "normalized_boxes",
                "resize_strategy",
                "mean",
                "std",
            ):
                if hasattr(provider_metadata, metadata_field) and getattr(
                    provider_metadata, metadata_field
                ) != getattr(metadata, metadata_field):
                    raise InferenceError("Reloaded model metadata does not match the recipe")

    def _build_replacement(
        self, recipe: ActiveRecipe
    ) -> tuple[ModelMetadata, Any, Any, ModelMetadata]:
        if self._provider_factory is None:
            raise InferenceError("Active recipe requires a model artifact reload")
        metadata = self._metadata_for_recipe(recipe)
        previous_metadata = self._config.model_metadata
        replacement_config = self._config.model_copy(deep=True)
        replacement_config.model_metadata = metadata
        provider = None
        try:
            provider = self._provider_factory(recipe, metadata)
            if provider is self._provider:
                raise InferenceError("Recipe reload must return a distinct inference provider")
            self._validate_replacement_provider(provider, metadata)
            if isinstance(self._pipeline, SequentialPipeline):
                pipeline = SequentialPipeline(config=replacement_config, provider=provider)
            elif self._pipeline_factory is not None:
                pipeline = self._pipeline_factory(replacement_config, provider)
            else:
                raise InferenceError("The active pipeline cannot be replaced safely")
            return metadata, provider, pipeline, previous_metadata
        except Exception:
            if provider is not None and provider is not self._provider:
                close_provider = getattr(provider, "close", None)
                if callable(close_provider):
                    with contextlib.suppress(Exception):
                        close_provider()
            raise

    def _commit_recipe(
        self,
        recipe: ActiveRecipe,
        metadata: ModelMetadata,
        provider: Any,
        pipeline: Any,
    ) -> None:
        self._recipe = recipe
        self._rules = recipe.rule_configs()
        self._provider = provider
        self._pipeline = pipeline
        self._config.model_metadata = metadata
        self._loaded_identity = (metadata.model_id, metadata.model_version)
        if hasattr(provider, "_metadata"):
            provider._metadata = metadata
        if self._stage_executor is not None and hasattr(self._stage_executor, "_config"):
            self._stage_executor._config = self._config
        self._configure_recipe_tracking(recipe)

    def _configure_recipe_tracking(self, recipe: ActiveRecipe) -> None:
        with self._tracking_lock:
            self._configure_recipe_tracking_locked(recipe)

    def _configure_recipe_tracking_locked(self, recipe: ActiveRecipe) -> None:
        zones = recipe.tracking_zones or self._config.tracking_zones
        self._zone_processor = ZoneEventProcessor(
            zones,
            max_tracks=self._config.tracking_max_tracks,
            track_ttl_seconds=self._config.tracking_track_ttl_seconds,
        )
        self._tracking_enabled = (
            self._config.tracking_enabled or bool(zones) or self._tracker is not None
        )
        if self._tracking_enabled and self._tracker is None:
            from crystal_runtime.tracking.bytetrack import ByteTrackAdapter

            self._tracker = ByteTrackAdapter()
        self._reset_tracking_session()

    def _reset_buffers_for_recipe(self) -> None:
        for buffer in (self._buffer, self._trigger_buffer):
            reset = getattr(buffer, "reset", None)
            if not callable(reset):
                raise InferenceError("The frame buffer cannot be reset for recipe reconciliation")
            reset()

    def _reconcile_recipe(self, recipe: ActiveRecipe, generation: str) -> None:
        was_running = self.running
        old_state = (
            self._recipe,
            self._rules,
            self._provider,
            self._pipeline,
            self._config.model_metadata,
            self._loaded_identity,
        )
        replacement = None
        try:
            self.stop()
            if self._stop_had_live_workers:
                raise InferenceError("Runtime workers did not stop; recipe was not applied")
            replacement = self._build_replacement(recipe)
            metadata, provider, pipeline, _previous = replacement
            if recipe.stages and self._stage_executor is None:
                raise InferenceError("Active recipe stages require a stage executor.")
            self._reset_buffers_for_recipe()
            self._commit_recipe(recipe, metadata, provider, pipeline)
            self._recipe_error = None
            self._allow_restart = True
            self.start()
            self._set_applied_generation(generation)
            old_provider = old_state[2]
            if old_provider is not provider:
                with contextlib.suppress(Exception):
                    old_provider.close()
        except Exception as exc:
            if replacement is not None and replacement[1] is not old_state[2]:
                with contextlib.suppress(Exception):
                    replacement[1].close()
            with contextlib.suppress(Exception):
                self.stop()
            restart_allowed = was_running and not self._stop_had_live_workers
            (
                self._recipe,
                self._rules,
                self._provider,
                self._pipeline,
                self._config.model_metadata,
                self._loaded_identity,
            ) = old_state
            if self._stage_executor is not None and hasattr(self._stage_executor, "_config"):
                self._stage_executor._config = self._config
            self._allow_restart = True
            try:
                self._reset_buffers_for_recipe()
                if restart_allowed:
                    self.start()
            except Exception as restart_error:
                self._recipe_error = restart_error
                self._stop_event.set()
                self._allow_restart = True
                self._record_error(restart_error)
            else:
                if restart_allowed:
                    self._recipe_error = None
                    self._record_error(exc, status="reconnecting")
                else:
                    self._recipe_error = exc
                    self._stop_event.set()
                    self._record_error(exc)
        finally:
            self._reconciling = False
            self._reconcile_thread = None

    def _validate_recipe(self, recipe: ActiveRecipe) -> None:
        if not recipe.stages or self._stage_executor is None:
            return
        try:
            manifest_from_recipe(recipe)
        except Exception as exc:
            raise InferenceError("Active recipe stage manifest is invalid") from exc

    def set_recipe(self, recipe: ActiveRecipe) -> None:
        """Apply a recipe or supervise an atomic replacement generation."""
        self._validate_recipe(recipe)
        generation = _recipe_generation(recipe)
        self._set_desired_generation(generation)
        if self._recipe is not None:
            same_deployment = (
                self._recipe.recipe_version_id,
                self._recipe.checksum,
                _recipe_generation(self._recipe),
            ) == (recipe.recipe_version_id, recipe.checksum, generation)
            if same_deployment and self._recipe.tracking_zones != recipe.tracking_zones:
                self._recipe = recipe
                self._configure_recipe_tracking(recipe)
                self._set_applied_generation(generation)
                return
            if same_deployment:
                return
            if self._reconciling:
                raise InferenceError("A recipe reconciliation is already in progress")
            if self._provider_factory is None:
                error = InferenceError(
                    "Active recipe change requires artifact reload and a supervised restart; "
                    "runtime stopped"
                )
                self._recipe_error = error
                self._stop_event.set()
                self._record_error(error)
                raise error
            self._reconciling = True
            self._reconcile_thread = threading.Thread(
                target=self._reconcile_recipe,
                args=(recipe, generation),
                name="crystal-recipe-reconciliation",
                daemon=True,
            )
            self._reconcile_thread.start()
            return
        if self._threads:
            error = InferenceError("Stop capture before applying the initial recipe")
            self._recipe_error = error
            self._stop_event.set()
            self._record_error(error)
            raise error
        if recipe.stages and self._stage_executor is None:
            error = InferenceError("Active recipe stages require a stage executor.")
            self._recipe_error = error
            self._stop_event.set()
            self._record_error(error)
            raise error
        loaded_id, loaded_version = self._loaded_identity
        metadata = self._metadata_for_recipe(recipe)
        # Stage-only recipes execute their own immutable artifacts and do not
        # use the primary provider. Every other recipe must reload a mismatched
        # primary model instead of pairing it with new recipe metadata.
        model_mismatch = not recipe.stages and (
            metadata.model_version != loaded_version
            or loaded_id not in {metadata.model_id, recipe.model_version_id}
            or metadata != self._config.model_metadata
        )
        if model_mismatch and self._provider_factory is None:
            error = InferenceError(
                "Active recipe requires a model artifact reload; "
                "live model switching is unavailable"
            )
            self._recipe_error = error
            self._stop_event.set()
            self._record_error(error)
            raise error
        if model_mismatch:
            old_state = (
                self._recipe,
                self._rules,
                self._provider,
                self._pipeline,
                self._config.model_metadata,
                self._loaded_identity,
            )
            replacement = None
            try:
                replacement = self._build_replacement(recipe)
                metadata, provider, pipeline, _previous = replacement
                self._commit_recipe(recipe, metadata, provider, pipeline)
                self._recipe_error = None
                self._set_applied_generation(generation)
            except Exception as exc:
                if replacement is not None and replacement[1] is not old_state[2]:
                    with contextlib.suppress(Exception):
                        replacement[1].close()
                (
                    self._recipe,
                    self._rules,
                    self._provider,
                    self._pipeline,
                    self._config.model_metadata,
                    self._loaded_identity,
                ) = old_state
                if self._stage_executor is not None and hasattr(self._stage_executor, "_config"):
                    self._stage_executor._config = self._config
                self._recipe_error = exc
                self._stop_event.set()
                self._record_error(exc)
                raise
            old_provider = old_state[2]
            if old_provider is not provider:
                with contextlib.suppress(Exception):
                    old_provider.close()
            return
        self._commit_recipe(recipe, metadata, self._provider, self._pipeline)
        self._recipe_error = None
        self._set_applied_generation(generation)

    def stop(self, timeout: float = 2.0) -> None:
        """Stop workers, wake blocked queues, and release the acquisition source."""
        self._stop_had_live_workers = False
        self._stop_event.set()
        self._buffer.close()
        self._trigger_buffer.close()
        # Closing the source wakes a worker blocked in acquire(); joining first
        # can otherwise wait for the full join timeout forever.
        close_source = getattr(self.source, "close", None)
        if callable(close_source):
            with contextlib.suppress(Exception):
                close_source()
        with self._state_lock:
            contexts = list(self._trigger_ids.values())
        for context in contexts:
            if not context.event.is_set():
                context.deadline = time.monotonic()
                context.error = TriggerTimeoutError("Runtime stopped before trigger completed")
                self._remember_trigger(context)
                context.event.set()
        workers = list(self._threads)
        if self._sync_context is not None and not self._sync_context.event.is_set():
            self._sync_context.deadline = time.monotonic()
            self._sync_context.error = TriggerTimeoutError(
                "Runtime stopped before trigger completed"
            )
            self._remember_trigger(self._sync_context)
            self._sync_context.event.set()
        if self._sync_thread is not None:
            workers.append(self._sync_thread)
        live_workers = []
        for thread in workers:
            if thread is threading.current_thread():
                continue
            if thread.ident is None:
                live_workers.append(thread)
                continue
            thread.join(timeout=timeout)
            if thread.is_alive():
                live_workers.append(thread)
        self._stop_had_live_workers = bool(live_workers)
        if live_workers:
            self._record_error(InferenceError("Runtime workers did not stop before shutdown"))
        with self._state_lock:
            self._trigger_ids.clear()
            self._trigger_contexts.clear()
        if self.heartbeat is not None:
            self.heartbeat.stop(timeout=timeout)
        if self.recipe_synchronizer is not None:
            self.recipe_synchronizer.stop(timeout=timeout)
        with self._health_lock:
            if self.health.status not in {"error", "reconnecting"}:
                self.health.status = "stopped"
        if self.heartbeat is not None and self._ever_started:
            send_once = getattr(self.heartbeat, "send_once", None)
            if callable(send_once):
                # Preserve the capture/setup error if the final delivery also fails.
                with contextlib.suppress(Exception):
                    send_once()
        self._done_event.set()
        self._threads = [thread for thread in workers if thread.is_alive() or thread.ident is None]

    def close(self) -> None:
        if self._closed:
            return
        self.stop()
        if self._provider is not None:
            close_provider = getattr(self._provider, "close", None)
            if callable(close_provider):
                close_provider()
        if self._stage_executor is not None:
            close_executor = getattr(self._stage_executor, "close", None)
            if callable(close_executor):
                close_executor()
        self._closed = True

    def __enter__(self) -> ContinuousPipeline:
        self.start()
        return self

    def __exit__(self, *_args) -> None:
        self.close()


ContinuousProcessor = ContinuousPipeline
LiveInspectionPipeline = ContinuousPipeline

__all__ = ["ContinuousPipeline", "ContinuousProcessor", "LiveInspectionPipeline"]
