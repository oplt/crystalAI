"""Step 7 bounded buffer and triggered-path tests."""

import importlib

import numpy as np
import pytest

from crystal_runtime.contracts import ImageFrame


def _load(module_name: str):
    spec = importlib.util.find_spec(module_name)
    assert spec is not None, f"Step 7 module is missing: {module_name}"
    return importlib.import_module(module_name)


def _frame(value: int = 0) -> ImageFrame:
    return ImageFrame(
        source="fake",
        image=np.full((2, 3, 3), value, dtype=np.uint8),
        width=3,
        height=2,
        channels=3,
    )


def test_drop_oldest_counts_the_evicted_continuous_frame() -> None:
    module = _load("crystal_runtime.pipeline.frame_buffer")
    buffer = module.BoundedFrameBuffer(capacity=1, policy=module.DropPolicy.DROP_OLDEST)
    first = _frame(1)
    second = _frame(2)

    assert buffer.put(first).accepted
    result = buffer.put(second)

    assert result.accepted
    assert result.dropped
    assert buffer.dropped_count == 1
    assert buffer.get_nowait() is second


def test_drop_newest_rejects_only_the_new_continuous_frame() -> None:
    module = _load("crystal_runtime.pipeline.frame_buffer")
    buffer = module.BoundedFrameBuffer(capacity=1, policy=module.DropPolicy.DROP_NEWEST)
    first = _frame(1)

    buffer.put(first)
    result = buffer.put(_frame(2))

    assert not result.accepted
    assert result.dropped
    assert buffer.dropped_count == 1
    assert buffer.get_nowait() is first


def test_block_policy_reports_backpressure_without_dropping() -> None:
    module = _load("crystal_runtime.pipeline.frame_buffer")
    buffer = module.BoundedFrameBuffer(capacity=1, policy=module.DropPolicy.BLOCK)
    first = _frame(1)
    buffer.put(first)

    result = buffer.put(_frame(2), timeout=0.001)

    assert not result.accepted
    assert not result.dropped
    assert result.reason == "backpressure"
    assert buffer.backpressure_count == 1
    assert buffer.get_nowait() is first


def test_trigger_buffer_times_out_instead_of_dropping_a_trigger() -> None:
    module = _load("crystal_runtime.pipeline.frame_buffer")
    buffer = module.TriggerFrameBuffer(capacity=1)
    first = _frame(1)
    buffer.put(first, timeout=0.001)

    try:
        buffer.put(_frame(2), timeout=0.001)
    except module.TriggerTimeoutError:
        pass
    else:
        raise AssertionError("a full trigger buffer must report a timeout")

    assert buffer.qsize == 1
    assert buffer.get_nowait() is first


def test_trigger_buffer_requires_a_finite_acceptance_timeout() -> None:
    module = _load("crystal_runtime.pipeline.frame_buffer")
    buffer = module.TriggerFrameBuffer(capacity=1)

    with pytest.raises(ValueError, match="finite"):
        buffer.put(_frame(), timeout=None)
