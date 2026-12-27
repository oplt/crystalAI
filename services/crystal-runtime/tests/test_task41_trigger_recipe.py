"""Regression tests for fresh product triggers and recipe generations."""

from __future__ import annotations

import hashlib
import queue
import threading
import time
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import ActiveRecipe, ImageFrame
from crystal_runtime.exceptions import InferenceError, TriggerTimeoutError
from crystal_runtime.inference.mock import MockInferenceProvider
from crystal_runtime.pipeline.continuous import ContinuousPipeline, _recipe_generation


class QueueSource:
    camera_id = "camera-1"

    def __init__(self) -> None:
        self.frames = queue.Queue()
        self.closed = threading.Event()

    def open(self) -> None:
        self.closed.clear()

    def acquire(self) -> ImageFrame:
        while True:
            try:
                frame = self.frames.get(timeout=0.05)
            except queue.Empty:
                if self.closed.is_set():
                    raise StopIteration from None
                continue
            if frame is None:
                raise StopIteration
            return frame

    def close(self) -> None:
        self.closed.set()
        self.frames.put(None)


class Publisher:
    camera_id = "camera-1"

    def __init__(self) -> None:
        self.calls = []

    def publish_result(self, result, **kwargs):
        self.calls.append((result, kwargs))
        return None


class CountingProvider(MockInferenceProvider):
    def __init__(self, metadata) -> None:
        super().__init__(metadata)
        self.calls = 0

    def predict(self, image):
        self.calls += 1
        return super().predict(image)


def _frame(value: int = 100, *, acquired_at=None, camera_id="camera-1") -> ImageFrame:
    return ImageFrame(
        source="camera",
        image=np.full((64, 64, 3), value, dtype=np.uint8),
        width=64,
        height=64,
        channels=3,
        acquired_at=acquired_at or datetime.now(UTC),
        camera_id=camera_id,
    )


def _pipeline(source=None, publisher=None, provider=None):
    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    provider = provider or CountingProvider(config.model_metadata)
    return ContinuousPipeline(
        config=config,
        provider=provider,
        source=source or QueueSource(),
        event_publisher=publisher or Publisher(),
    )


def _recipe(generation: str, *, version: str = "demo-v1", checksum: str = "one"):
    return ActiveRecipe(
        camera_id="camera-1",
        station_id="station-1",
        deployment_id="deployment-1",
        recipe_id="recipe-1",
        recipe_version_id="recipe-version-1",
        model_version_id=f"model-version-{version}",
        model_id="default-detector",
        model_version=version,
        recipe_version="1",
        checksum=checksum,
        deployment_generation=generation,
    )


def test_legacy_generation_changes_with_recipe_content() -> None:
    recipe = _recipe("generation-1").model_copy(update={"deployment_generation": None})
    changed = recipe.model_copy(
        update={"rules": [{"type": "object_presence", "class_name": "class_0"}]}
    )
    assert _recipe_generation(recipe) != _recipe_generation(changed)


def test_fresh_trigger_uses_new_frame_with_camera_and_window() -> None:
    source = QueueSource()
    publisher = Publisher()
    pipeline = _pipeline(source, publisher)
    try:
        pipeline.start()
        trigger_id = pipeline.request_trigger(trigger_id="product-1", timeout=1)
        source.frames.put(_frame(140))
        result = pipeline.wait_for_trigger(trigger_id, timeout=1)

        assert result.image_width == 64
        assert len(publisher.calls) == 1
        published_frame = publisher.calls[0][1]["frame"]
        assert published_frame.camera_id == "camera-1"
        assert published_frame.trigger_id == "product-1"
        assert published_frame.acquisition_started_at is not None
        assert published_frame.acquisition_ended_at is not None
    finally:
        pipeline.close()


def test_fresh_trigger_does_not_consume_preview_buffer() -> None:
    pipeline = _pipeline()
    pipeline._ever_started = True
    preview = _frame(10)
    pipeline._buffer.put(preview)
    try:
        trigger_id = pipeline.request_trigger(trigger_id="fresh-product", timeout=0.5)
        fresh = _frame(140)
        assert pipeline._route_acquired_frame(fresh)
        accepted = pipeline._trigger_buffer.get_nowait()
        assert accepted is fresh
        pipeline._process_with_context(accepted, pipeline._trigger_contexts[id(accepted)])
        result = pipeline.wait_for_trigger(trigger_id, timeout=0.5)
        assert result.image_width == 64
        assert pipeline._buffer.get_nowait() is preview
    finally:
        pipeline.close()


def test_stale_fresh_frame_fails_without_preview_substitution() -> None:
    pipeline = _pipeline()
    pipeline._ever_started = True
    try:
        trigger_id = pipeline.request_trigger(trigger_id="stale-fresh", timeout=0.1)
        stale = _frame(acquired_at=datetime.now(UTC) - timedelta(days=1))
        assert pipeline._route_acquired_frame(stale)
        with pytest.raises(TriggerTimeoutError, match="window|stale"):
            pipeline.wait_for_trigger(trigger_id, timeout=0.1)
        assert pipeline._buffer.empty
        assert pipeline._trigger_buffer.empty
    finally:
        pipeline.close()


def test_stale_explicit_frame_cannot_be_a_product_trigger() -> None:
    publisher = Publisher()
    pipeline = _pipeline(publisher=publisher)
    stale = _frame(acquired_at=datetime.now(UTC) - timedelta(days=1))
    try:
        with pytest.raises(TriggerTimeoutError, match="window|stale"):
            pipeline.trigger(stale, trigger_id="stale-product", timeout=0.05)
        assert all(
            call[1].get("rule_evaluation", {}).get("decision") != "PASS" for call in publisher.calls
        )
    finally:
        pipeline.close()


def test_duplicate_completed_trigger_returns_original_result() -> None:
    provider = CountingProvider(ModelMetadata(input_width=64, input_height=64))
    pipeline = _pipeline(provider=provider)
    try:
        first = pipeline.trigger(_frame(100), trigger_id="product-1", timeout=0.5)
        second = pipeline.trigger(_frame(200), trigger_id="product-1", timeout=0.5)
        assert second == first
        assert provider.calls == 1
    finally:
        pipeline.close()


def test_trigger_event_ids_are_collision_safe_and_legacy_compatible() -> None:
    def published_event_id(camera_id: str, trigger_id: str) -> str:
        config = RuntimeConfig(
            provider="mock",
            model_metadata=ModelMetadata(input_width=64, input_height=64),
            camera_id=camera_id,
        )
        source = QueueSource()
        source.camera_id = camera_id
        publisher = Publisher()
        publisher.camera_id = camera_id
        pipeline = ContinuousPipeline(
            config=config,
            provider=CountingProvider(config.model_metadata),
            source=source,
            event_publisher=publisher,
        )
        try:
            pipeline.trigger(_frame(camera_id=camera_id), trigger_id=trigger_id, timeout=0.5)
            return publisher.calls[0][1]["event_id"]
        finally:
            pipeline.close()

    first = published_event_id("camera:west", "product")
    second = published_event_id("camera", "west:product")

    assert first != second
    legacy = published_event_id("camera", "product")
    assert legacy == hashlib.sha256(b"camera:product").hexdigest()


def test_published_trigger_uses_camera_identity_from_acquisition_source() -> None:
    publisher = Publisher()
    publisher.camera_id = None
    pipeline = _pipeline(publisher=publisher)
    try:
        pipeline.trigger(_frame(), trigger_id="camera-identified-product", timeout=0.5)
        assert publisher.calls[0][1]["camera_id"] == "camera-1"
    finally:
        pipeline.close()


def test_completed_trigger_identity_cannot_be_reassigned_to_another_inspection() -> None:
    pipeline = _pipeline()
    try:
        pipeline.trigger(
            _frame(), trigger_id="inspection-bound-product", inspection_id="inspection-1"
        )
        with pytest.raises(TriggerTimeoutError, match="another inspection"):
            pipeline.trigger(
                _frame(200),
                trigger_id="inspection-bound-product",
                inspection_id="inspection-2",
            )
    finally:
        pipeline.close()


def test_duplicate_pending_trigger_uses_the_original_capture_and_result() -> None:
    provider = CountingProvider(ModelMetadata(input_width=64, input_height=64))
    pipeline = _pipeline(provider=provider)
    pipeline._ever_started = True
    try:
        first_id = pipeline.submit_trigger(
            _frame(100), trigger_id="pending-product", inspection_id="inspection-1"
        )
        duplicate_id = pipeline.submit_trigger(
            _frame(200), trigger_id="pending-product", inspection_id="inspection-1"
        )
        assert duplicate_id == first_id
        assert pipeline._trigger_buffer.qsize == 1
        with pytest.raises(TriggerTimeoutError, match="another inspection"):
            pipeline.submit_trigger(
                _frame(250), trigger_id="pending-product", inspection_id="inspection-2"
            )

        accepted = pipeline._trigger_buffer.get_nowait()
        assert accepted is not None
        assert accepted.image[0, 0, 0] == 100
        pipeline._process_with_context(accepted, pipeline._trigger_contexts[id(accepted)])
        result = pipeline.wait_for_trigger(first_id, timeout=0.5)
        assert result is not None
        assert provider.calls == 1
    finally:
        pipeline.close()


def test_duplicate_fresh_trigger_reuses_the_existing_capture_request() -> None:
    pipeline = _pipeline()
    pipeline._ever_started = True
    try:
        first_id = pipeline.request_trigger(
            trigger_id="fresh-product", inspection_id="inspection-1", timeout=0.5
        )
        duplicate_id = pipeline.request_trigger(
            trigger_id="fresh-product", inspection_id="inspection-1", timeout=0.5
        )
        assert duplicate_id == first_id
        with pytest.raises(TriggerTimeoutError, match="another inspection"):
            pipeline.request_trigger(
                trigger_id="fresh-product", inspection_id="inspection-2", timeout=0.5
            )
        assert len(pipeline._trigger_ids) == 1
    finally:
        pipeline.close()


def test_initial_reload_failure_is_fail_closed_and_reports_generation() -> None:
    def failing_factory(_recipe, _metadata):
        raise InferenceError("initial artifact is invalid")

    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    original_metadata = config.model_metadata.model_dump()
    pipeline = ContinuousPipeline(
        config=config,
        provider=CountingProvider(config.model_metadata),
        source=QueueSource(),
        provider_factory=failing_factory,
    )
    try:
        with pytest.raises(InferenceError, match="initial artifact"):
            pipeline.set_recipe(_recipe("generation-1", version="v2", checksum="two"))
        assert pipeline.health.desired_deployment_generation == "generation-1"
        assert pipeline.health.applied_deployment_generation is None
        assert "initial artifact" in pipeline.health.last_error
        assert pipeline._config.model_metadata.model_dump() == original_metadata
        assert pipeline.active_recipe is None
        assert pipeline._stop_event.is_set()
    finally:
        pipeline.close()


def test_initial_recipe_reloads_model_when_stage_executor_is_configured() -> None:
    from crystal_runtime.pipeline.stages import StageExecutor

    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    old_provider = CountingProvider(config.model_metadata)
    replacements = []

    def provider_factory(_recipe, metadata):
        provider = CountingProvider(metadata)
        replacements.append(provider)
        return provider

    pipeline = ContinuousPipeline(
        config=config,
        provider=old_provider,
        source=QueueSource(),
        provider_factory=provider_factory,
        stage_executor=StageExecutor(config=config),
    )
    try:
        pipeline.set_recipe(_recipe("generation-1", version="v2", checksum="two"))

        assert pipeline._provider is replacements[0]
        assert pipeline._config.model_metadata.model_version == "v2"
        assert pipeline.active_recipe.checksum == "two"
        assert old_provider._closed
    finally:
        pipeline.close()


def test_invalid_stage_manifest_is_rejected_before_recipe_is_applied() -> None:
    from crystal_runtime.pipeline.stages import StageExecutor

    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    pipeline = ContinuousPipeline(
        config=config,
        provider=CountingProvider(config.model_metadata),
        source=QueueSource(),
        stage_executor=StageExecutor(config=config),
    )
    recipe = _recipe("generation-1")
    recipe.stages = [{"provider": "unknown-provider", "options": {}}]
    try:
        with pytest.raises(InferenceError, match="manifest|invalid"):
            pipeline.set_recipe(recipe)

        assert pipeline.active_recipe is None
        assert pipeline.health.applied_deployment_generation is None
    finally:
        pipeline.close()


def test_failed_recipe_reload_never_applies_new_metadata() -> None:
    pipeline = _pipeline()
    try:
        pipeline.set_recipe(_recipe("generation-1"))
        assert pipeline.health.desired_deployment_generation == "generation-1"
        assert pipeline.health.applied_deployment_generation == "generation-1"
        original_metadata = pipeline._config.model_metadata.model_dump()

        with pytest.raises(InferenceError, match="reload|stopped"):
            pipeline.set_recipe(_recipe("generation-2", version="v2", checksum="two"))

        assert pipeline.health.desired_deployment_generation == "generation-2"
        assert pipeline.health.applied_deployment_generation == "generation-1"
        assert pipeline._config.model_metadata.model_dump() == original_metadata
        assert pipeline.active_recipe.checksum == "one"
    finally:
        pipeline.close()


def test_successful_recipe_reconciliation_restarts_with_new_generation() -> None:
    class RestartableSource(QueueSource):
        def close(self) -> None:
            self.closed.set()

    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    old_provider = CountingProvider(config.model_metadata)
    replacements = []

    def provider_factory(recipe, metadata):
        provider = CountingProvider(metadata)
        replacements.append(provider)
        return provider

    source = RestartableSource()
    pipeline = ContinuousPipeline(
        config=config,
        provider=old_provider,
        source=source,
        event_publisher=Publisher(),
        provider_factory=provider_factory,
    )
    try:
        pipeline.set_recipe(_recipe("generation-1"))
        pipeline.start()
        pipeline.set_recipe(_recipe("generation-2", version="v2", checksum="two"))
        deadline = time.monotonic() + 2
        while pipeline.health.applied_deployment_generation != "generation-2":
            assert time.monotonic() < deadline, pipeline.health.last_error
            time.sleep(0.01)

        assert pipeline.active_recipe.checksum == "two"
        assert pipeline._config.model_metadata.model_version == "v2"
        assert pipeline._provider is replacements[0]
        assert old_provider._closed
        assert pipeline.health.desired_deployment_generation == "generation-2"
        assert pipeline.health.applied_deployment_generation == "generation-2"
    finally:
        pipeline.close()


def test_wait_timeout_does_not_poison_an_inflight_trigger() -> None:
    class SlowProvider(CountingProvider):
        def predict(self, image):
            time.sleep(0.05)
            return super().predict(image)

    provider = SlowProvider(ModelMetadata(input_width=64, input_height=64))
    pipeline = _pipeline(provider=provider)
    try:
        pipeline.start()
        trigger_id = pipeline.submit_trigger(_frame(), trigger_id="slow-product", timeout=0.5)
        with pytest.raises(TriggerTimeoutError):
            pipeline.wait_for_trigger(trigger_id, timeout=0.001)
        result = pipeline.wait_for_trigger(trigger_id, timeout=0.5)
        assert result.image_width == 64
    finally:
        pipeline.close()


def test_completed_trigger_does_not_consume_pending_capacity() -> None:
    pipeline = _pipeline()
    pipeline._ever_started = True
    try:
        for index in range(3):
            trigger_id = f"product-{index}"
            pipeline.submit_trigger(_frame(index), trigger_id=trigger_id, timeout=0.5)
            accepted = pipeline._trigger_buffer.get_nowait()
            assert accepted is not None
            pipeline._process_with_context(accepted, pipeline._trigger_contexts[id(accepted)])
        assert pipeline._trigger_ids == {}
    finally:
        pipeline.close()


def test_metadata_change_without_reload_is_rejected_without_mutation() -> None:
    pipeline = _pipeline()
    original_metadata = pipeline._config.model_metadata.model_dump()
    recipe = _recipe("generation-1")
    recipe.model_metadata = {"input_width": 32}
    try:
        with pytest.raises(InferenceError, match="reload"):
            pipeline.set_recipe(recipe)
        assert pipeline._config.model_metadata.model_dump() == original_metadata
        assert pipeline.active_recipe is None
        assert pipeline.health.applied_deployment_generation is None
    finally:
        pipeline.close()


def test_replacement_build_does_not_publish_new_metadata_before_validation() -> None:
    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    original_metadata = config.model_metadata.model_dump()
    observed = []
    pipeline = None

    def provider_factory(_recipe, metadata):
        observed.append((pipeline._config.model_metadata.model_dump(), metadata.model_dump()))
        return CountingProvider(metadata)

    pipeline = ContinuousPipeline(
        config=config,
        provider=CountingProvider(config.model_metadata),
        source=QueueSource(),
        event_publisher=Publisher(),
        provider_factory=provider_factory,
    )
    try:
        pipeline.set_recipe(_recipe("generation-1", version="v2", checksum="two"))
        assert observed
        assert observed[0][0] == original_metadata
        assert observed[0][1]["model_version"] == "v2"
        assert pipeline._config.model_metadata.model_version == "v2"
    finally:
        pipeline.close()


def test_duplicate_completed_trigger_survives_recipe_reconciliation() -> None:
    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    old_provider = CountingProvider(config.model_metadata)

    def provider_factory(_recipe, metadata):
        return CountingProvider(metadata)

    pipeline = ContinuousPipeline(
        config=config,
        provider=old_provider,
        source=QueueSource(),
        provider_factory=provider_factory,
    )
    try:
        pipeline.set_recipe(_recipe("generation-1"))
        first = pipeline.trigger(_frame(100), trigger_id="product-stable", timeout=0.5)
        pipeline.set_recipe(_recipe("generation-2", version="v2", checksum="two"))
        deadline = time.monotonic() + 2
        while pipeline._reconciling:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        second = pipeline.trigger(_frame(200), trigger_id="product-stable", timeout=0.5)
        assert second == first
        assert old_provider.calls == 1
    finally:
        pipeline.close()


def test_reload_rejects_old_provider_without_closing_last_good_provider() -> None:
    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    old_provider = CountingProvider(config.model_metadata)
    original_metadata = config.model_metadata.model_dump()
    pipeline = ContinuousPipeline(
        config=config,
        provider=old_provider,
        source=QueueSource(),
        provider_factory=lambda _recipe, _metadata: old_provider,
    )
    recipe = _recipe("generation-1")
    recipe.model_metadata = {"input_width": 32}
    try:
        with pytest.raises(InferenceError, match="provider|metadata|reload"):
            pipeline.set_recipe(recipe)
        assert pipeline._config.model_metadata.model_dump() == original_metadata
        assert old_provider.metadata.input_width == 64
        assert not old_provider._closed
        assert pipeline.active_recipe is None
    finally:
        pipeline.close()


def test_recipe_metadata_merge_preserves_unspecified_discovery_fields() -> None:
    config = RuntimeConfig(provider="mock", model_metadata=ModelMetadata())
    pipeline = ContinuousPipeline(
        config=config,
        provider=MockInferenceProvider(config.model_metadata),
        source=QueueSource(),
    )
    try:
        metadata = pipeline._metadata_for_recipe(_recipe("generation-1"))
        assert "input_width" not in metadata.model_fields_set
        assert "input_height" not in metadata.model_fields_set
        assert metadata.input_width == 640
        assert metadata.input_height == 640
    finally:
        pipeline.close()


def test_reconciliation_does_not_apply_while_old_worker_is_alive(monkeypatch) -> None:
    class RestartableSource(QueueSource):
        def close(self) -> None:
            self.closed.set()

    class BlockingProvider(CountingProvider):
        def __init__(self, metadata) -> None:
            super().__init__(metadata)
            self.entered = threading.Event()
            self.release = threading.Event()

        def predict(self, image):
            self.entered.set()
            self.release.wait(5)
            return super().predict(image)

    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    old_provider = BlockingProvider(config.model_metadata)
    pipeline = ContinuousPipeline(
        config=config,
        provider=old_provider,
        source=RestartableSource(),
        event_publisher=Publisher(),
        provider_factory=lambda _recipe, metadata: CountingProvider(metadata),
    )
    original_stop = pipeline.stop
    monkeypatch.setattr(pipeline, "stop", lambda timeout=2.0: original_stop(0.01))
    try:
        pipeline.set_recipe(_recipe("generation-1"))
        pipeline.start()
        pipeline.submit_trigger(_frame(), trigger_id="blocked-product", timeout=1)
        assert old_provider.entered.wait(1)
        pipeline.set_recipe(_recipe("generation-2", version="v2", checksum="two"))
        deadline = time.monotonic() + 2
        while pipeline._reconciling:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert pipeline.health.applied_deployment_generation == "generation-1"
        assert pipeline.active_recipe.checksum == "one"
        assert pipeline._provider is old_provider
        assert "did not stop" in pipeline.health.last_error
    finally:
        old_provider.release.set()
        pipeline.close()


def test_failed_reconciliation_restarts_last_good_generation() -> None:
    class RestartableSource(QueueSource):
        def close(self) -> None:
            self.closed.set()

    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )

    def failing_factory(_recipe, _metadata):
        raise InferenceError("replacement artifact is invalid")

    pipeline = ContinuousPipeline(
        config=config,
        provider=CountingProvider(config.model_metadata),
        source=RestartableSource(),
        event_publisher=Publisher(),
        provider_factory=failing_factory,
    )
    try:
        pipeline.set_recipe(_recipe("generation-1"))
        pipeline.start()
        pipeline.set_recipe(_recipe("generation-2", version="v2", checksum="two"))
        deadline = time.monotonic() + 2
        while pipeline._reconciling:
            assert time.monotonic() < deadline
            time.sleep(0.01)

        assert pipeline.running
        assert pipeline.active_recipe.checksum == "one"
        assert pipeline.health.desired_deployment_generation == "generation-2"
        assert pipeline.health.applied_deployment_generation == "generation-1"
        assert "replacement artifact" in pipeline.health.last_error
    finally:
        pipeline.close()
