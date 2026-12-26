"""Independent continuous acquisition/inference loops and triggered inspection."""

from __future__ import annotations

import hashlib
import math
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from crystal_runtime.config import RuntimeConfig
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


@dataclass
class _TriggerContext:
    trigger_id: str
    inspection_id: str | None = None
    deadline: float = float("inf")
    event: threading.Event = field(default_factory=threading.Event)
    result: PipelineResult | None = None
    rule_evaluation: Any = None
    error: Exception | None = None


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
        max_frames: int | None = None,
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
        self.heartbeat = heartbeat
        self.recipe_synchronizer = recipe_synchronizer
        self._stage_executor = stage_executor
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
        self._trigger_contexts: dict[int, _TriggerContext] = {}
        self._trigger_ids: dict[str, _TriggerContext] = {}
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
        with self._health_lock:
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
        trigger_id = trigger_context.trigger_id if trigger_context is not None else ""
        event_id = hashlib.sha256(
            f"{camera_id}:{self._session_id}:{frame_number}:{trigger_id}".encode()
        ).hexdigest()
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
            trigger_context.event.set()
        if publication_error is not None:
            # The original event id may already have been ingested. Never replace
            # its payload with a different error event during failure handling.
            return
        self._publish_error(frame, actual_error, frame_number, trigger_context=trigger_context)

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
                if self.max_frames is not None and acquired >= self.max_frames:
                    break
                try:
                    acquire_with_reconnect = getattr(self.source, "acquire_with_reconnect", None)
                    if callable(acquire_with_reconnect):
                        frame = acquire_with_reconnect()
                    else:
                        frame = self.source.acquire()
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
                    continue
                self._register_frame(frame)
                acquired += 1
                write = self._buffer.put(frame)
                if write.dropped:
                    self._increment_health("frames_dropped")
                if write.reason == "closed":
                    break
        except Exception as exc:
            if not self._stop_event.is_set():
                self._record_error(exc)
        finally:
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
                trigger_context.event.set()
        except Exception as exc:
            self._handle_processing_error(frame, exc, trigger_context=trigger_context)
        finally:
            if trigger_context is not None:
                with self._state_lock:
                    self._trigger_contexts.pop(id(frame), None)
                    if (
                        isinstance(trigger_context.error, TriggerTimeoutError)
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
        if self._ever_started:
            raise RuntimeError("a stopped continuous pipeline cannot be restarted")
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

    def submit_trigger(
        self,
        frame: ImageFrame,
        *,
        inspection_id: str | None = None,
        timeout: float | None = None,
        trigger_id: str | None = None,
    ) -> str:
        """Queue a triggered frame without applying the continuous drop policy."""
        if not self._ever_started or self._stop_event.is_set() or self._closed:
            error = TriggerTimeoutError("Runtime is not accepting queued triggers")
            self._increment_health("missed_triggers")
            self._record_error(error)
            raise error
        timeout = self._trigger_timeout(timeout)
        trigger_id = trigger_id or str(uuid4())
        context = _TriggerContext(
            trigger_id=trigger_id, inspection_id=inspection_id, deadline=time.monotonic() + timeout
        )
        with self._state_lock:
            if trigger_id in self._trigger_ids or id(frame) in self._trigger_contexts:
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
            self._increment_health("missed_triggers")
            self._record_error(exc)
            if isinstance(exc, TriggerTimeoutError):
                raise
            raise TriggerTimeoutError(f"Trigger could not be queued: {exc}") from exc
        return trigger_id

    def wait_for_trigger(self, trigger_id: str, *, timeout: float | None = None) -> PipelineResult:
        """Wait for a queued trigger and report late completion explicitly."""
        timeout = self._trigger_timeout(timeout)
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
                    self._trigger_ids.pop(trigger_id, None)

    def _await_trigger(self, context: _TriggerContext, timeout: float) -> PipelineResult:
        context.deadline = min(context.deadline, time.monotonic() + timeout)
        if not context.event.wait(timeout):
            error = TriggerTimeoutError(f"Triggered inspection timed out: {context.trigger_id}")
            context.deadline = time.monotonic()
            context.error = error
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
        if self._closed or (self._ever_started and self._stop_event.is_set()):
            raise TriggerTimeoutError("Runtime is not accepting triggered captures")
        if not self.running:
            if not self._sync_slot.acquire(blocking=False):
                self._increment_health("missed_triggers")
                raise TriggerTimeoutError("Triggered capture is busy; product was not accepted")
            context = _TriggerContext(
                trigger_id=trigger_id or str(uuid4()),
                inspection_id=inspection_id,
                deadline=time.monotonic() + timeout,
            )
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

    def set_recipe(self, recipe: ActiveRecipe) -> None:
        """Apply a synchronized recipe's rules and model metadata identity."""
        if self._recipe is not None:
            if (self._recipe.recipe_version_id, self._recipe.checksum) == (
                recipe.recipe_version_id,
                recipe.checksum,
            ):
                return
            error = InferenceError("Active recipe changed; restart runtime to apply it atomically")
            self._recipe_error = error
            self._stop_event.set()
            raise error
        if self._threads:
            raise InferenceError("Stop capture before applying the initial recipe")
        if recipe.stages and self._stage_executor is None:
            error = InferenceError("Active recipe stages require a stage executor.")
            self._recipe_error = error
            self._stop_event.set()
            self._record_error(error)
            raise error
        loaded_id, loaded_version = self._loaded_identity
        if self._stage_executor is None and (
            recipe.model_version != loaded_version
            or loaded_id not in {recipe.model_id, recipe.model_version_id}
        ):
            error = InferenceError(
                "Active recipe requires a model artifact reload; "
                "live model switching is unavailable"
            )
            self._recipe_error = error
            self._stop_event.set()
            self._record_error(error)
            raise error
        self._recipe = recipe
        self._rules = recipe.rule_configs()
        metadata = self._config.model_metadata
        values = dict(recipe.model_metadata)
        values.update(recipe.preprocessing)
        if recipe.model_id is not None:
            values["model_id"] = recipe.model_id
        if recipe.model_version is not None:
            values["model_version"] = recipe.model_version
        for key in (
            "model_id",
            "model_version",
            "input_width",
            "input_height",
            "input_name",
            "output_name",
            "class_names",
            "normalized_boxes",
            "resize_strategy",
        ):
            if key in values and hasattr(metadata, key):
                setattr(metadata, key, values[key])
        if self._provider is not None and hasattr(self._provider, "_metadata"):
            self._provider._metadata = metadata

    def stop(self, timeout: float = 2.0) -> None:
        """Stop workers, wake blocked queues, and release the acquisition source."""
        self._stop_event.set()
        self._buffer.close()
        self._trigger_buffer.close()
        with self._state_lock:
            contexts = list(self._trigger_ids.values())
        for context in contexts:
            if not context.event.is_set():
                context.deadline = time.monotonic()
                context.error = TriggerTimeoutError("Runtime stopped before trigger completed")
                context.event.set()
        workers = list(self._threads)
        if self._sync_context is not None and not self._sync_context.event.is_set():
            self._sync_context.deadline = time.monotonic()
            self._sync_context.error = TriggerTimeoutError(
                "Runtime stopped before trigger completed"
            )
            self._sync_context.event.set()
        if self._sync_thread is not None:
            workers.append(self._sync_thread)
        for thread in workers:
            if thread is not threading.current_thread():
                thread.join(timeout=timeout)
        with self._state_lock:
            self._trigger_ids.clear()
            self._trigger_contexts.clear()
        if self.heartbeat is not None:
            self.heartbeat.stop(timeout=timeout)
        if self.recipe_synchronizer is not None:
            self.recipe_synchronizer.stop(timeout=timeout)
        close_source = getattr(self.source, "close", None)
        if callable(close_source):
            close_source()
        with self._health_lock:
            if self.health.status not in {"error", "reconnecting"}:
                self.health.status = "stopped"
        self._done_event.set()
        self._threads = []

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
