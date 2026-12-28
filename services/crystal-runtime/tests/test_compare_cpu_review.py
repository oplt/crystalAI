"""Regression tests for the independent P2 benchmark review."""

import asyncio
import copy
import gc
import json
import struct
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_compare_cpu import compare_cpu


def _payload_pair() -> tuple[dict, dict]:
    rule_evaluation = {
        "decision": "PASS",
        "results": [
            {
                "rule_type": "object_absence",
                "passed": True,
                "decision_on_fail": "FAIL",
                "message": "",
                "details": {},
            }
        ],
    }
    runtime = {
        "execution_provider": "CPUExecutionProvider",
        "onnxruntime_version": "1.30.0",
        "device": "cpu",
    }
    cli = {
        "model_id": "model",
        "model_version": "v1",
        "model_version_id": "version",
        "runtime": runtime,
        "rule_evaluation": rule_evaluation,
        "detections": [],
    }
    ipc = {
        "model_id": "model",
        "model_version": "v1",
        "model_version_id": "version",
        "lineage": copy.deepcopy(runtime),
        "rule_evaluation": copy.deepcopy(rule_evaluation),
        "detections": [],
    }
    return cli, ipc


def test_parity_requires_rule_decision_and_complete_runtime_lineage() -> None:
    cli, ipc = _payload_pair()
    del cli["rule_evaluation"]["decision"]
    with pytest.raises(RuntimeError, match="rule"):
        compare_cpu._assert_parity(cli, ipc, tolerance=0.0001)

    cli, ipc = _payload_pair()
    del cli["runtime"]["device"]
    del ipc["lineage"]["device"]
    with pytest.raises(RuntimeError, match="device"):
        compare_cpu._assert_parity(cli, ipc, tolerance=0.0001)


def test_parity_compares_individual_rule_outcomes() -> None:
    cli, ipc = _payload_pair()
    ipc["rule_evaluation"]["results"][0]["passed"] = False

    with pytest.raises(RuntimeError, match="rule"):
        compare_cpu._assert_parity(cli, ipc, tolerance=0.0001)


def test_cli_response_parser_rejects_non_object_json() -> None:
    with pytest.raises(compare_cpu.BenchmarkCallError, match="object"):
        compare_cpu._parse_cli_response(b"[]")


def test_sample_deadline_includes_client_queue_wait() -> None:
    async def run() -> list[dict]:
        first_started = asyncio.Event()
        release_first = asyncio.Event()
        second_started = asyncio.Event()
        release_second = asyncio.Event()

        async def call(index: int, _accepted_wall: float) -> dict:
            if index == 0:
                first_started.set()
                await release_first.wait()
            else:
                second_started.set()
                await release_second.wait()
            return {"inference_time_ms": 1.0}

        task = asyncio.create_task(
            compare_cpu._sample(call, count=2, rate=1000, concurrency=1, indexed=True, timeout=0.4)
        )
        await first_started.wait()
        await asyncio.sleep(0.1)
        release_first.set()
        await second_started.wait()
        # Release at 0.45s: after the 0.4s admission deadline, but before a
        # fresh 0.4s timeout would expire for the second call at 0.5s.
        await asyncio.sleep(0.35)
        release_second.set()
        return await asyncio.wait_for(task, timeout=1)

    samples = asyncio.run(run())

    assert [sample["outcome"] for sample in samples] == ["success", "timeout"]
    assert samples[1]["error_code"] == "RUNTIME_TIMEOUT"


def test_cli_cancellation_kills_and_waits_for_subprocess(monkeypatch) -> None:
    class FakeProcess:
        pid = 123

        def __init__(self) -> None:
            self.returncode = None
            self.killed = False
            self.waited = False
            self.started = asyncio.Event()

        async def communicate(self) -> tuple[bytes, bytes]:
            self.started.set()
            await asyncio.Event().wait()
            return b"", b""

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

        async def wait(self) -> int:
            self.waited = True
            self.returncode = -9
            return self.returncode

    process = FakeProcess()

    async def create_process(*_args, **_kwargs):
        return process

    monkeypatch.setattr(compare_cpu.asyncio, "create_subprocess_exec", create_process)
    args = SimpleNamespace(
        model=Path("model.onnx"),
        image=Path("image.png"),
        model_id="model",
        model_version="v1",
        timeout=10,
    )

    async def run() -> None:
        task = asyncio.create_task(compare_cpu._cli_call(args, {}, [], "version"))
        await process.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert process.killed
    assert process.waited


def test_child_peak_rss_does_not_inherit_lifetime_high_water_mark(monkeypatch) -> None:
    monkeypatch.setattr(compare_cpu, "_child_resource_usage", lambda: (0.0, 999999))
    tracker = compare_cpu.ProcessResourceTracker()
    tracker._peak_rss_bytes = 1234

    snapshot = tracker.snapshot()

    assert snapshot["child_peak_rss_bytes"] == 1234


def test_warm_churn_preserves_initial_warm_version_and_warmup_selection() -> None:
    workload = {
        "models": [
            {"model_id": "a", "model_version_id": "a-v1"},
            {"model_id": "b", "model_version_id": "b-v1"},
        ],
        "images": [{"path": Path("image.png")}],
    }

    specs = compare_cpu._request_specs(workload, 4, phase="warm", repetition=0, churn_every=1)
    warmups = compare_cpu._warmup_specs(specs)

    assert "-warm-" in specs[0]["model_version_id"]
    assert "-churn-" not in specs[0]["model_version_id"]
    assert "-churn-" not in specs[1]["model_version_id"]
    assert "-churn-" in specs[2]["model_version_id"]
    assert len(warmups) == 2
    assert all("-churn-" not in spec["model_version_id"] for spec in warmups)


def test_churn_summary_ignores_round_robin_model_switches() -> None:
    workload = {
        "models": [
            {"model_id": "a", "model_version_id": "a-v1"},
            {"model_id": "b", "model_version_id": "b-v1"},
        ],
        "images": [{"path": Path("image.png")}],
    }
    specs = compare_cpu._request_specs(workload, 4, phase="warm", repetition=0)

    assert compare_cpu._churn_summary(specs)["version_changes"] == 0


def test_manifest_rejects_duplicate_model_version_identities(tmp_path: Path) -> None:
    model = tmp_path / "model.onnx"
    image = tmp_path / "image.png"
    model.write_bytes(b"model")
    image.write_bytes(b"image")
    manifest = tmp_path / "workload.json"
    manifest.write_text(
        json.dumps(
            {
                "models": [
                    {"path": "model.onnx", "model_version_id": "duplicate"},
                    {"path": "model.onnx", "model_version_id": "duplicate"},
                ],
                "images": ["image.png"],
            }
        )
    )

    with pytest.raises(ValueError, match="unique"):
        compare_cpu._load_workload(SimpleNamespace(workload=manifest, rules=None))


def test_ipc_timeout_cleanup_does_not_leak_wait_closed_coroutine(monkeypatch) -> None:
    body = json.dumps({"accepted": True}).encode()

    class Reader:
        def __init__(self) -> None:
            self.calls = 0

        async def readexactly(self, size: int) -> bytes:
            self.calls += 1
            if self.calls == 1:
                return struct.pack("!I", len(body))
            await asyncio.sleep(0.05)
            return body

    class Writer:
        def write(self, _payload: bytes) -> None:
            pass

        async def drain(self) -> None:
            pass

        def close(self) -> None:
            pass

        async def wait_closed(self) -> None:
            await asyncio.sleep(1)

    async def open_connection(_path: str):
        return Reader(), Writer()

    monkeypatch.setattr(compare_cpu.asyncio, "open_unix_connection", open_connection)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(TimeoutError):
            asyncio.run(compare_cpu._ipc_call(Path("unused.sock"), {}, timeout=0.02))
        gc.collect()

    assert not [item for item in caught if issubclass(item.category, RuntimeWarning)]
