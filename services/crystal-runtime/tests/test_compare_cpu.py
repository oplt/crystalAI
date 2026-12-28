"""Focused tests for the CPU rollout benchmark's measurement accounting."""

import asyncio
import importlib.util
import json
import struct
from pathlib import Path
from types import SimpleNamespace

_SPEC = importlib.util.spec_from_file_location(
    "compare_cpu", Path(__file__).resolve().parents[1] / "benchmarks" / "compare_cpu.py"
)
compare_cpu = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(compare_cpu)


def test_sample_keeps_error_and_timeout_terminal_outcomes() -> None:
    outcomes = iter((RuntimeError("inference failed"), TimeoutError("late response")))

    async def call() -> dict:
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return {"inference_time_ms": 1.0}

    samples = asyncio.run(compare_cpu._sample(call, count=2, rate=1000, concurrency=1))

    assert [sample["outcome"] for sample in samples] == ["error", "timeout"]
    assert samples[0]["error_code"] == "CALL_FAILED"
    assert samples[1]["error_code"] == "RUNTIME_TIMEOUT"
    assert all(sample["payload"] is None for sample in samples)
    assert all(sample["total_ms"] >= 0 for sample in samples)
    assert all(sample["completed_at_s"] >= 0 for sample in samples)


def test_sample_classifies_server_timeout_response() -> None:
    async def call() -> dict:
        raise compare_cpu.BenchmarkCallError("RUNTIME_TIMEOUT", "deadline exceeded")

    samples = asyncio.run(compare_cpu._sample(call, count=1, rate=1000, concurrency=1))

    assert samples[0]["outcome"] == "timeout"
    assert samples[0]["error_code"] == "RUNTIME_TIMEOUT"


def test_summary_includes_unsuccessful_requests_in_rates_and_latency() -> None:
    samples = [
        {
            "outcome": "success",
            "error_code": None,
            "total_ms": 10.0,
            "client_queue_ms": 2.0,
            "completed_at_s": 1.0,
            "queue_depth": 1,
            "payload": {"inference_time_ms": 1.0},
        },
        {
            "outcome": "timeout",
            "error_code": "RUNTIME_TIMEOUT",
            "total_ms": 30.0,
            "client_queue_ms": 4.0,
            "completed_at_s": 2.0,
            "queue_depth": 3,
            "payload": None,
        },
    ]

    summary = compare_cpu._summary(samples, persistent=False)

    assert summary["count"] == 2
    assert summary["successful_count"] == 1
    assert summary["error_count"] == 1
    assert summary["timeout_count"] == 1
    assert summary["error_rate"] == 0.5
    assert summary["timeout_rate"] == 0.5
    assert summary["end_to_end_ms"]["p50"] == 20.0
    assert summary["client_queue_ms"]["p95"] == 3.9
    assert summary["client_queue_depth"] == {"max": 3, "mean": 2.0}
    assert summary["inference_time_ms"] == {"p50": 1.0, "p95": 1.0, "p99": 1.0}


def test_indexed_sample_passes_original_acceptance_time() -> None:
    seen = []

    async def call(index: int, accepted_wall: float) -> dict:
        seen.append((index, accepted_wall))
        return {"inference_time_ms": 1.0}

    samples = asyncio.run(
        compare_cpu._sample(call, count=1, rate=1000, concurrency=1, indexed=True)
    )

    assert seen[0][0] == 0
    assert isinstance(seen[0][1], float)
    assert samples[0]["outcome"] == "success"


def test_parity_report_retains_outcome_mismatches() -> None:
    left = [{"outcome": "success", "payload": {}}]
    right = [{"outcome": "timeout", "error_code": "RUNTIME_TIMEOUT", "payload": None}]

    mismatches = compare_cpu._parity_mismatches(left, right, tolerance=0.0001)

    assert len(mismatches) == 1
    assert "outcome" in mismatches[0]


def test_parity_report_rejects_matching_failures() -> None:
    left = [{"outcome": "timeout", "error_code": "RUNTIME_TIMEOUT", "payload": None}]
    right = [{"outcome": "timeout", "error_code": "RUNTIME_TIMEOUT", "payload": None}]

    mismatches = compare_cpu._parity_mismatches(left, right, tolerance=0.0001)

    assert mismatches == ["request 0: both paths failed with RUNTIME_TIMEOUT"]


def test_process_resource_tracker_samples_rss_and_cpu(monkeypatch) -> None:
    cpu_values = iter((1.0, 1.25, 1.25))
    rss_values = iter((4096, 8192, 8192))
    monkeypatch.setattr(compare_cpu, "_proc_cpu_seconds", lambda _pid: next(cpu_values))
    monkeypatch.setattr(compare_cpu, "_proc_rss_bytes", lambda _pid: next(rss_values))
    tracker = compare_cpu.ProcessResourceTracker()
    tracker.register(SimpleNamespace(pid=42))

    tracker.sample()
    tracker.sample()
    snapshot = tracker.snapshot()

    assert snapshot["sampled_rss_bytes"] == 8192
    assert snapshot["sampled_peak_rss_bytes"] == 8192
    assert snapshot["sampled_cpu_seconds"] == 0.25


def test_ipc_call_preserves_result_when_peer_close_fails(monkeypatch) -> None:
    response = {"accepted": True, "request_id": "request-1"}
    body = json.dumps(response).encode()

    class Reader:
        def __init__(self) -> None:
            self.parts = [struct.pack("!I", len(body)), body]

        async def readexactly(self, size: int) -> bytes:
            return self.parts.pop(0)

    class Writer:
        def write(self, _payload: bytes) -> None:
            pass

        async def drain(self) -> None:
            pass

        def close(self) -> None:
            pass

        async def wait_closed(self) -> None:
            raise ConnectionResetError("peer already closed")

    async def open_connection(_path: str):
        return Reader(), Writer()

    monkeypatch.setattr(compare_cpu.asyncio, "open_unix_connection", open_connection)

    result = asyncio.run(compare_cpu._ipc_call(Path("unused.sock"), {}, timeout=1))

    assert result == response
