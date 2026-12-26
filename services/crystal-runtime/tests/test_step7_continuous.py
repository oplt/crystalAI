"""Step 7 continuous and triggered processing tests with simulated sources."""

import importlib
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import ImageFrame
from crystal_runtime.inference.mock import MockInferenceProvider


def _load(module_name: str):
    spec = importlib.util.find_spec(module_name)
    assert spec is not None, f"Step 7 module is missing: {module_name}"
    return importlib.import_module(module_name)


def _frame(value: int = 100) -> ImageFrame:
    return ImageFrame(
        source="simulated",
        image=np.full((64, 64, 3), value, dtype=np.uint8),
        width=64,
        height=64,
        channels=3,
    )


class FiniteSource:
    def __init__(self, frames) -> None:
        self.frames = list(frames)
        self.opened = False
        self.closed = False

    def open(self) -> None:
        self.opened = True
        self.closed = False

    def acquire(self) -> ImageFrame:
        if not self.opened:
            self.open()
        if not self.frames:
            raise StopIteration
        return self.frames.pop(0)

    def close(self) -> None:
        self.closed = True
        self.opened = False


class RecordingPublisher:
    def __init__(self) -> None:
        self.calls = []

    def publish_result(self, result, **kwargs):
        self.calls.append((result, kwargs))
        return SimpleNamespace(status="accepted", inspection_id="inspection-1")


def _pipeline(source, publisher=None, **kwargs):
    continuous = _load("crystal_runtime.pipeline.continuous")
    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    provider = MockInferenceProvider(config.model_metadata)
    return continuous.ContinuousPipeline(
        config=config,
        provider=provider,
        source=source,
        event_publisher=publisher or RecordingPublisher(),
        **kwargs,
    )


def test_run_once_processes_a_simulated_frame_and_updates_health() -> None:
    publisher = RecordingPublisher()
    pipeline = _pipeline(FiniteSource([_frame()]), publisher)

    result = pipeline.run_once()

    assert result.image_width == 64
    assert pipeline.health.frames_acquired == 1
    assert pipeline.health.frames_inferred == 1
    assert len(publisher.calls) == 1
    pipeline.close()


def test_independent_loops_drain_recorded_frames() -> None:
    publisher = RecordingPublisher()
    pipeline = _pipeline(FiniteSource([_frame(1), _frame(2)]), publisher)

    pipeline.start()
    finished = pipeline.wait(timeout=2)

    assert finished
    assert pipeline.health.frames_acquired == 2
    assert pipeline.health.frames_inferred == 2
    assert len(publisher.calls) == 2
    pipeline.close()


def test_triggered_frame_is_processed_without_missed_trigger_counter() -> None:
    publisher = RecordingPublisher()
    pipeline = _pipeline(FiniteSource([]), publisher)

    result = pipeline.trigger(_frame(), timeout=0.5)

    assert result.image_width == 64
    assert pipeline.health.missed_triggers == 0
    assert pipeline.health.trigger_timeouts == 0
    assert len(publisher.calls) == 1
    pipeline.close()


def test_full_trigger_path_reports_missed_trigger_without_dropping_it() -> None:
    buffer_module = _load("crystal_runtime.pipeline.frame_buffer")
    trigger_buffer = buffer_module.TriggerFrameBuffer(capacity=1)
    trigger_buffer.put(_frame(1), timeout=0.001)
    pipeline = _pipeline(FiniteSource([]), trigger_buffer=trigger_buffer)

    with pytest.raises(buffer_module.TriggerTimeoutError):
        pipeline.submit_trigger(_frame(2), timeout=0.001)

    assert pipeline.health.missed_triggers == 1
    assert trigger_buffer.get_nowait().image[0, 0, 0] == 1
    pipeline.close()


def test_sequential_pipeline_accepts_an_already_acquired_frame() -> None:
    from crystal_runtime.pipeline.executor import SequentialPipeline

    assert hasattr(SequentialPipeline, "run_frame"), "pre-acquired frame boundary is missing"
    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )
    provider = MockInferenceProvider(config.model_metadata)

    result = SequentialPipeline(config=config, provider=provider).run_frame(_frame())

    assert result.image_width == 64
    assert result.image_height == 64


def test_triggered_processing_is_independent_of_blocked_continuous_inference() -> None:
    continuous = _load("crystal_runtime.pipeline.continuous")
    config = RuntimeConfig(
        provider="mock",
        model_metadata=ModelMetadata(input_width=64, input_height=64),
    )

    class BlockingProvider(MockInferenceProvider):
        def __init__(self) -> None:
            super().__init__(config.model_metadata)
            self.first_started = threading.Event()
            self.release = threading.Event()
            self.calls = 0
            self.calls_lock = threading.Lock()

        def predict(self, image):
            with self.calls_lock:
                call = self.calls
                self.calls += 1
            if call == 0:
                self.first_started.set()
                self.release.wait(2)
            return super().predict(image)

    class BlockingSource:
        def __init__(self) -> None:
            self.sent = False
            self.release = provider.release

        def open(self) -> None:
            return None

        def acquire(self) -> ImageFrame:
            if not self.sent:
                self.sent = True
                return _frame(1)
            self.release.wait(2)
            raise StopIteration

        def close(self) -> None:
            self.release.set()

    provider = BlockingProvider()
    pipeline = continuous.ContinuousPipeline(
        config=config,
        provider=provider,
        source=BlockingSource(),
        event_publisher=RecordingPublisher(),
    )
    try:
        pipeline.start()
        assert provider.first_started.wait(1)
        try:
            result = pipeline.trigger(_frame(2), timeout=0.2)
        except Exception as exc:
            pytest.fail(f"triggered inspection was blocked by continuous inference: {exc}")
        assert result.image_width == 64
    finally:
        provider.release.set()
        pipeline.close()


def test_publish_failure_does_not_publish_a_different_error_envelope() -> None:
    class FailingPublisher:
        def __init__(self) -> None:
            self.calls = []
            self.camera_id = "cam-1"

        def publish_result(self, _result, **kwargs):
            self.calls.append(kwargs)
            raise RuntimeError("network down")

    publisher = FailingPublisher()
    pipeline = _pipeline(FiniteSource([]), publisher)
    try:
        with pytest.raises(RuntimeError, match="network down"):
            pipeline.trigger(_frame(), timeout=0.5)
        assert len(publisher.calls) == 1
    finally:
        pipeline.close()


def test_active_recipe_cannot_relabel_an_unloaded_model() -> None:
    contracts = importlib.import_module("crystal_runtime.contracts")
    pipeline = _pipeline(FiniteSource([]))
    recipe = contracts.ActiveRecipe(
        camera_id="cam-1",
        station_id="station-1",
        deployment_id="deployment-1",
        recipe_id="recipe-1",
        recipe_version_id="recipe-version-1",
        model_version_id="model-version-1",
        model_id="model-from-recipe",
        model_version="v2",
        recipe_version="2",
        checksum="checksum-1",
        rules=[{"type": "object_presence", "class_name": "class_0"}],
        preprocessing={"input_width": 32, "input_height": 32},
    )
    try:
        from crystal_runtime.exceptions import InferenceError

        original = pipeline._config.model_metadata.model_dump()
        with pytest.raises(InferenceError, match="artifact reload"):
            pipeline.set_recipe(recipe)
        assert pipeline._config.model_metadata.model_dump() == original
        assert pipeline._recipe is None
    finally:
        pipeline.close()
