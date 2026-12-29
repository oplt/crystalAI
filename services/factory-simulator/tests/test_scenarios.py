import asyncio
import hashlib
from uuid import uuid4

import pytest

from factory_simulator.scenarios import (
    load_checked_frame,
    publish_frame,
    replay_event_id,
    run_scenario,
)


def test_identity_is_stable_within_run_and_distinct_across_runs():
    assert replay_event_id("run", "station", 1, 1, "part") == replay_event_id(
        "run", "station", 1, 1, "part"
    )
    assert replay_event_id("run", "station", 1, 1, "part") != replay_event_id(
        "next", "station", 1, 1, "part"
    )


def test_immutable_publication(tmp_path):
    identity = str(uuid4())
    publish_frame(tmp_path, identity, b"image", {"product_id": "part"})
    publish_frame(tmp_path, identity, b"image", {"product_id": "part"})
    with pytest.raises(ValueError):
        publish_frame(tmp_path, identity, b"changed", {"product_id": "part"})


def test_checksum_and_traversal(tmp_path):
    (tmp_path / "frame").write_bytes(b"image")
    checksum = hashlib.sha256(b"image").hexdigest()
    assert load_checked_frame(tmp_path, "frame", checksum, 10) == b"image"
    for name in ("../frame", "/frame"):
        with pytest.raises(ValueError):
            load_checked_frame(tmp_path, name, checksum, 10)


def test_scheduler_uses_logical_clock_without_sleeping():
    now = [0.0]

    async def sleep(seconds):
        now[0] += seconds

    async def dispatch(event):
        return now[0]

    scenario = {
        "schema_version": 1,
        "scenario_id": "normal",
        "max_result_wait_seconds": 1,
        "events": [{"offset_ms": 0}, {"offset_ms": 100}],
    }
    result = asyncio.run(run_scenario(scenario, dispatch, clock=lambda: now[0], sleep=sleep))
    assert [entry["outcome"] for entry in result] == [0, 0.1]


def test_published_frame_reaches_runtime_without_changing_bytes(tmp_path):
    import base64
    from datetime import UTC, datetime, timedelta

    from crystal_runtime.acquisition.replay import ReplayAcquisition
    from crystal_runtime.industrial.contracts import IndustrialTriggerMessage

    identity = replay_event_id("run", "station", 1, 1, "part")
    # Use a real encoded image, not a stand-in byte string.
    import cv2
    import numpy as np

    ok, encoded = cv2.imencode(".png", np.full((2, 2, 3), 42, dtype=np.uint8))
    assert ok
    content = encoded.tobytes()
    publish_frame(
        tmp_path,
        identity,
        content,
        {
            "filename": "frame.png",
            "content_type": "image/png",
            "product_id": "part",
        },
    )
    now = datetime.now(UTC)
    trigger = IndustrialTriggerMessage(
        sequence_id=identity,
        product_id="part",
        issued_at=now,
        expires_at=now + timedelta(seconds=10),
    )
    assert base64.b64decode(ReplayAcquisition(tmp_path).capture(trigger)["image_base64"]) == content


def test_ack_waits_for_matching_actual_result(monkeypatch):
    from factory_simulator.server import FactorySimulatorServer, SimulatorConfig

    simulator = FactorySimulatorServer(SimulatorConfig())
    observed = []
    results = [None, {"sequence_id": "id", "product_id": "part", "inspection_id": "inspection"}]
    monkeypatch.setattr(simulator._mqtt, "matching_result", lambda *_: results.pop(0))
    monkeypatch.setattr(simulator._mqtt, "acknowledge", lambda *args: observed.append(args))

    async def sleep(_):
        assert observed == []

    monkeypatch.setattr("factory_simulator.server.asyncio.sleep", sleep)
    result = asyncio.run(
        simulator.await_result_and_ack({"sequence_id": "id", "product_id": "part"})
    )
    assert observed == [("id", "part")]
    assert result["inspection_id"] == "inspection"


def test_result_timeout_never_emits_successful_ack(monkeypatch):
    from factory_simulator.server import FactorySimulatorServer, SimulatorConfig

    simulator = FactorySimulatorServer(SimulatorConfig())
    ticks = iter([0, 31])
    monkeypatch.setattr("factory_simulator.server.time.monotonic", lambda: next(ticks))
    monkeypatch.setattr(simulator._mqtt, "acknowledge", lambda *_: pytest.fail("Unsafe ack"))
    # Do not run asyncio's own clock with the patched time module.
    coroutine = simulator.await_result_and_ack({"sequence_id": "id", "product_id": "part"})
    with pytest.raises(TimeoutError):
        coroutine.send(None)
