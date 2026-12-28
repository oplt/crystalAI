"""Compare real ONNX CLI and local IPC latency at the same offered request rate.

Run with the runtime's CPU environment and an operator supplied detection model,
image, and matching model metadata. Results describe this host and this workload
only; the script never downloads an artifact or promotes a deployment.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import platform
import struct
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import onnxruntime as ort


def _percentiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    if not ordered:
        return {}
    result = {}
    for label, fraction in (("p50", 0.5), ("p95", 0.95), ("p99", 0.99)):
        position = (len(ordered) - 1) * fraction
        lower = int(position)
        upper = min(lower + 1, len(ordered) - 1)
        result[label] = round(
            ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower), 3
        )
    return result


def _cli_options(metadata: dict[str, Any]) -> list[str]:
    mapping = {
        "input_width": "--input-width",
        "input_height": "--input-height",
        "input_name": "--input-name",
        "output_name": "--output-name",
        "output_format": "--output-format",
        "output_layout": "--output-layout",
        "resize_strategy": "--resize-strategy",
        "confidence_threshold": "--confidence",
        "iou_threshold": "--iou",
        "max_detections": "--max-detections",
    }
    result = []
    for key, option in mapping.items():
        if metadata.get(key) is not None:
            result.extend((option, str(metadata[key])))
    if metadata.get("class_names"):
        result.extend(("--class-names", ",".join(metadata["class_names"])))
    if metadata.get("normalized_boxes"):
        result.append("--normalized-boxes")
    for key in ("mean", "std"):
        if metadata.get(key) is not None:
            result.extend((f"--{key}", *(str(item) for item in metadata[key])))
    return result


class BenchmarkCallError(RuntimeError):
    """A classified benchmark call failure suitable for aggregate reporting."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _parse_cli_response(stdout: bytes) -> dict:
    try:
        payload = json.loads(stdout)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise BenchmarkCallError("CONTRACT_INVALID", "One-shot response is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise BenchmarkCallError("CONTRACT_INVALID", "One-shot response must be a JSON object")
    return payload


async def _cli_call(
    args: argparse.Namespace,
    metadata: dict,
    rules: list,
    model_version_id: str,
    *,
    model: dict[str, Any] | None = None,
    image: dict[str, Any] | None = None,
    timeout_seconds: float | None = None,
) -> dict:
    timeout = args.timeout if timeout_seconds is None else timeout_seconds
    if timeout <= 0:
        raise TimeoutError("One-shot request deadline expired before process start")
    model = model or {
        "path": args.model,
        "model_id": args.model_id,
        "model_version": args.model_version,
    }
    image_path = image["path"] if image is not None else args.image
    command = [
        sys.executable,
        "-m",
        "crystal_runtime.cli",
        "--image",
        str(image_path),
        "--model",
        str(model["path"]),
        "--provider",
        "onnx",
        "--execution-profile",
        "cpu",
        "--model-id",
        model["model_id"],
        "--model-version",
        model["model_version"],
        "--model-version-id",
        model_version_id,
        "--inspection-id",
        "benchmark",
        "--rules",
        json.dumps(rules),
        *_cli_options(metadata),
    ]
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    tracker = getattr(args, "resource_tracker", None)
    if tracker is not None:
        tracker.register(process)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except BaseException:
        if process.returncode is None:
            try:
                process.kill()
            except OSError:
                pass
        try:
            await process.wait()
        except OSError:
            pass
        if tracker is not None:
            tracker.unregister(process)
        raise
    if tracker is not None:
        tracker.unregister(process)
    if process.returncode != 0:
        raise BenchmarkCallError(
            "RUNTIME_FAILED", f"One-shot inference failed: {stderr.decode()[-500:]}"
        )
    return _parse_cli_response(stdout)


async def _ipc_call(socket_path: Path, request: dict, timeout: float) -> dict:
    if timeout <= 0:
        raise TimeoutError("Persistent request deadline expired before connection")
    deadline = time.monotonic() + timeout

    def remaining() -> float:
        value = deadline - time.monotonic()
        if value <= 0:
            raise TimeoutError("Persistent request deadline expired")
        return value

    reader, writer = await asyncio.wait_for(
        asyncio.open_unix_connection(str(socket_path)), timeout=remaining()
    )
    try:
        payload = json.dumps(request, separators=(",", ":")).encode()
        writer.write(struct.pack("!I", len(payload)) + payload)
        await asyncio.wait_for(writer.drain(), timeout=remaining())
        header = await asyncio.wait_for(reader.readexactly(4), timeout=remaining())
        size = struct.unpack("!I", header)[0]
        if size > 64 * 1024 * 1024:
            raise RuntimeError("Persistent response exceeded the IPC limit")
        try:
            result = json.loads(
                await asyncio.wait_for(reader.readexactly(size), timeout=remaining())
            )
        except json.JSONDecodeError as exc:
            raise BenchmarkCallError(
                "CONTRACT_INVALID", "Persistent response is not valid JSON"
            ) from exc
        if not isinstance(result, dict):
            raise BenchmarkCallError("CONTRACT_INVALID", "Persistent response is not an object")
        if not result.get("accepted") or result.get("error_code"):
            code = str(result.get("error_code") or "CONTRACT_INVALID")
            raise BenchmarkCallError(code, f"Persistent inference failed: {code}")
        return result
    finally:
        try:
            writer.close()
            close_timeout = remaining()
            await asyncio.wait_for(writer.wait_closed(), timeout=close_timeout)
        except (OSError, TimeoutError):
            pass


def _parity_values_match(left: Any, right: Any, tolerance: float) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(left - right) <= tolerance
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _parity_values_match(left[key], right[key], tolerance) for key in left
        )
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            _parity_values_match(a, b, tolerance) for a, b in zip(left, right, strict=True)
        )
    return left == right


def _assert_parity(cli: dict, ipc: dict, tolerance: float) -> None:
    if not isinstance(cli, dict) or not isinstance(ipc, dict):
        raise RuntimeError("One-shot and persistent responses must be objects")
    for key in ("model_id", "model_version", "model_version_id"):
        if key not in cli or key not in ipc or cli[key] != ipc[key]:
            raise RuntimeError("One-shot and persistent model lineage differ")
    cli_runtime = cli.get("runtime")
    ipc_lineage = ipc.get("lineage")
    if not isinstance(cli_runtime, dict) or not isinstance(ipc_lineage, dict):
        raise RuntimeError("One-shot and persistent runtime lineage must be objects")
    for key in ("execution_provider", "onnxruntime_version", "device"):
        if key not in cli_runtime or key not in ipc_lineage:
            raise RuntimeError(f"One-shot and persistent {key} lineage is incomplete")
        if cli_runtime[key] != ipc_lineage[key]:
            raise RuntimeError(f"One-shot and persistent {key} differ")
    cli_rules = cli.get("rule_evaluation")
    ipc_rules = ipc.get("rule_evaluation")
    if (
        not isinstance(cli_rules, dict)
        or not isinstance(ipc_rules, dict)
        or "decision" not in cli_rules
        or "decision" not in ipc_rules
        or not isinstance(cli_rules.get("results"), list)
        or not isinstance(ipc_rules.get("results"), list)
    ):
        raise RuntimeError("One-shot and persistent rule evaluation contracts are incomplete")
    if cli_rules["decision"] != ipc_rules["decision"]:
        raise RuntimeError("One-shot and persistent decisions differ")
    if not _parity_values_match(cli_rules["results"], ipc_rules["results"], tolerance):
        raise RuntimeError("One-shot and persistent rule outcomes differ")
    left, right = cli["detections"], ipc["detections"]
    if not isinstance(left, list) or not isinstance(right, list):
        raise RuntimeError("One-shot and persistent detections must be lists")
    if len(left) != len(right):
        raise RuntimeError("One-shot and persistent detection counts differ")
    for a, b in zip(left, right, strict=True):
        if a["class_id"] != b["class_id"] or a["class_name"] != b["class_name"]:
            raise RuntimeError("One-shot and persistent classes differ")
        if not _parity_values_match(a["confidence"], b["confidence"], tolerance):
            raise RuntimeError("One-shot and persistent confidence differ")
        if not _parity_values_match(a["bbox"], b["bbox"], tolerance):
            raise RuntimeError("One-shot and persistent boxes differ")


def _parity_mismatches(
    cli_samples: list[dict], ipc_samples: list[dict], tolerance: float
) -> list[str]:
    if len(cli_samples) != len(ipc_samples):
        return ["One-shot and persistent sample counts differ"]
    mismatches = []
    for index, (left, right) in enumerate(zip(cli_samples, ipc_samples, strict=True)):
        left_outcome = left.get("outcome", "success")
        right_outcome = right.get("outcome", "success")
        if left_outcome != right_outcome:
            mismatches.append(
                f"request {index}: one-shot outcome {left_outcome} != persistent {right_outcome}"
            )
            continue
        if left_outcome != "success":
            left_code = left.get("error_code") or "CALL_FAILED"
            right_code = right.get("error_code") or "CALL_FAILED"
            if left_code != right_code:
                mismatches.append(f"request {index}: error codes differ")
            else:
                mismatches.append(f"request {index}: both paths failed with {left_code}")
            continue
        try:
            _assert_parity(left["payload"], right["payload"], tolerance)
        except Exception as exc:
            mismatches.append(f"request {index}: {exc}")
    return mismatches


def _error_code(exc: Exception) -> str:
    if isinstance(exc, TimeoutError):
        return "RUNTIME_TIMEOUT"
    return str(getattr(exc, "code", None) or "CALL_FAILED")


async def _sample(
    call,
    count: int,
    rate: float,
    concurrency: int,
    *,
    indexed: bool = False,
    timeout: float | None = None,
) -> list[dict]:
    gate = asyncio.Semaphore(concurrency)
    origin = time.perf_counter()
    pending = 0
    pending_lock = asyncio.Lock()

    async def one(index: int) -> dict:
        nonlocal pending
        due = origin + index / rate
        await asyncio.sleep(max(0.0, due - time.perf_counter()))
        queued = time.perf_counter()
        queued_wall = time.time()
        async with pending_lock:
            pending += 1
            queue_depth = pending
        started = queued
        payload = None
        outcome = "success"
        error_code = None
        try:
            async with gate:
                started = time.perf_counter()
                if timeout is None:
                    payload = await call(index, queued_wall) if indexed else await call()
                else:
                    remaining = timeout - (time.perf_counter() - queued)
                    if remaining <= 0:
                        raise TimeoutError("Request deadline expired while queued")
                    payload = await asyncio.wait_for(
                        call(index, queued_wall) if indexed else call(), timeout=remaining
                    )
        except TimeoutError as exc:
            outcome = "timeout"
            error_code = _error_code(exc)
        except Exception as exc:
            error_code = _error_code(exc)
            outcome = "timeout" if error_code == "RUNTIME_TIMEOUT" else "error"
        finally:
            ended = time.perf_counter()
            async with pending_lock:
                pending -= 1
        return {
            "outcome": outcome,
            "error_code": error_code,
            "total_ms": (ended - queued) * 1000,
            "client_queue_ms": (started - queued) * 1000,
            "completed_at_s": ended - origin,
            "queue_depth": queue_depth,
            "payload": payload,
        }

    return await asyncio.gather(*(one(index) for index in range(count)))


def _payload_percentiles(samples: list[dict], field: str) -> dict[str, float]:
    return _percentiles(
        [
            item["payload"][field]
            for item in samples
            if item.get("outcome", "success") == "success"
            and item.get("payload") is not None
            and field in item["payload"]
        ]
    )


def _summary(samples: list[dict], *, persistent: bool) -> dict:
    successful = [item for item in samples if item.get("outcome", "success") == "success"]
    duration = max((item["completed_at_s"] for item in samples), default=0.0)
    count = len(samples)
    error_count = count - len(successful)
    timeout_count = sum(
        item.get("outcome") == "timeout" or item.get("error_code") == "RUNTIME_TIMEOUT"
        for item in samples
    )
    queue_depths = [item.get("queue_depth", 0) for item in samples]
    result = {
        "count": count,
        "successful_count": len(successful),
        "error_count": error_count,
        "timeout_count": timeout_count,
        "error_rate": round(error_count / count, 6) if count else 0.0,
        "timeout_rate": round(timeout_count / count, 6) if count else 0.0,
        "completed_requests_per_second": round(count / duration, 3) if duration else 0.0,
        "successful_requests_per_second": (
            round(len(successful) / duration, 3) if duration else 0.0
        ),
        "end_to_end_ms": _percentiles([item["total_ms"] for item in samples]),
        "client_queue_ms": _percentiles([item["client_queue_ms"] for item in samples]),
        "client_queue_depth": {
            "max": max(queue_depths, default=0),
            "mean": round(sum(queue_depths) / count, 3) if count else 0.0,
        },
    }
    if persistent:
        for field in ("inference_time_ms", "session_wait_ms", "inference_queue_ms"):
            result[field] = _payload_percentiles(samples, field)
    else:
        result["inference_time_ms"] = _payload_percentiles(samples, "inference_time_ms")
    return result


def _metadata_for_model(value: Any, model_path: Path) -> dict[str, Any]:
    if isinstance(value, (str, Path)):
        value = json.loads(Path(value).read_text())
    if not isinstance(value, dict):
        raise ValueError("Model metadata must be a JSON object or metadata file")
    if "fixtures" not in value:
        return value
    matches = [
        item["metadata"] for item in value["fixtures"] if item.get("file") == model_path.name
    ]
    if len(matches) != 1:
        raise ValueError(f"Metadata does not identify one fixture for {model_path.name}")
    return matches[0]


def _artifact_checksum(path: Path, expected: str | None) -> str:
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if expected is not None and actual != expected:
        raise ValueError(f"Artifact checksum does not match the workload manifest: {path}")
    return actual


def _validate_model_version_ids(models: list[dict[str, Any]]) -> None:
    version_ids = [str(item.get("model_version_id", "")) for item in models]
    if any(not version_id for version_id in version_ids) or len(set(version_ids)) != len(
        version_ids
    ):
        raise ValueError("Model version identities must be unique")


def _load_workload(args: argparse.Namespace) -> dict[str, Any]:
    """Load either the legacy single-artifact flags or a workload manifest."""
    manifest_value = getattr(args, "workload", None)
    rules_path = getattr(args, "rules", None)
    if manifest_value is None:
        model_path = Path(args.model)
        metadata = _metadata_for_model(args.metadata, model_path)
        rules = json.loads(Path(rules_path).read_text()) if rules_path else []
        return {
            "models": [
                {
                    "path": model_path,
                    "metadata": metadata,
                    "model_id": args.model_id,
                    "model_version": args.model_version,
                    "model_version_id": args.model_version_id,
                    "sha256": _artifact_checksum(model_path, None),
                }
            ],
            "images": [{"path": Path(args.image), "sha256": _artifact_checksum(args.image, None)}],
            "rules": rules,
        }

    manifest_path = Path(manifest_value)
    raw = json.loads(manifest_path.read_text())
    if not isinstance(raw, dict) or not isinstance(raw.get("models"), list) or not raw["models"]:
        raise ValueError("Workload manifest requires a non-empty models list")
    if not isinstance(raw.get("images"), list) or not raw["images"]:
        raise ValueError("Workload manifest requires a non-empty images list")
    base = manifest_path.parent

    def resolve(value: Any) -> Path:
        path = Path(value)
        return path if path.is_absolute() else base / path

    models = []
    for item in raw["models"]:
        if not isinstance(item, dict) or not item.get("path"):
            raise ValueError("Each workload model requires a path")
        model_path = resolve(item["path"])
        metadata_value = item.get("metadata", {})
        if isinstance(metadata_value, (str, Path)):
            metadata_value = resolve(metadata_value)
        metadata = _metadata_for_model(metadata_value, model_path)
        model_id = str(item.get("model_id", model_path.stem))
        model_version = str(item.get("model_version", "v1"))
        models.append(
            {
                "path": model_path,
                "metadata": metadata,
                "model_id": model_id,
                "model_version": model_version,
                "model_version_id": str(
                    item.get("model_version_id", f"{model_id}-{model_version}")
                ),
                "sha256": _artifact_checksum(model_path, item.get("sha256")),
            }
        )

    _validate_model_version_ids(models)
    identities = [(item["model_id"], item["model_version"]) for item in models]
    if len(set(identities)) != len(identities):
        raise ValueError("Model identities must be unique")

    images = []
    for item in raw["images"]:
        if isinstance(item, (str, Path)):
            item = {"path": item}
        if not isinstance(item, dict) or not item.get("path"):
            raise ValueError("Each workload image requires a path")
        image_path = resolve(item["path"])
        images.append(
            {"path": image_path, "sha256": _artifact_checksum(image_path, item.get("sha256"))}
        )

    rules = raw.get("rules", [])
    if rules_path:
        rules = json.loads(Path(rules_path).read_text())
    if not isinstance(rules, list):
        raise ValueError("Workload rules must be a list")
    return {"models": models, "images": images, "rules": rules}


def _request_specs(
    workload: dict[str, Any],
    count: int,
    *,
    phase: str,
    repetition: int,
    churn_every: int = 0,
) -> list[dict[str, Any]]:
    """Build the same deterministic request schedule for CLI and IPC runs."""
    if phase not in {"cold", "warm"}:
        raise ValueError("Request phase must be cold or warm")
    if churn_every < 0:
        raise ValueError("churn_every must not be negative")
    models = workload["models"]
    _validate_model_version_ids(models)
    images = workload["images"]
    current_versions: dict[tuple[Any, Any], str] = {}
    occurrences: dict[tuple[Any, Any], int] = {}
    churn_index = 0
    specs = []
    for index in range(count):
        model = models[index % len(models)]
        image = images[index % len(images)]
        model_key = (model.get("model_id"), model["model_version_id"])
        if phase == "cold":
            version_id = f"{model['model_version_id']}-cold-{repetition}-{index}"
        else:
            occurrence = occurrences.get(model_key, 0)
            occurrences[model_key] = occurrence + 1
            current_versions.setdefault(model_key, f"{model['model_version_id']}-warm-{repetition}")
            if churn_every and occurrence > 0 and occurrence % churn_every == 0:
                churn_index += 1
                current_versions[model_key] = (
                    f"{model['model_version_id']}-churn-{repetition}-{churn_index}"
                )
            version_id = current_versions[model_key]
        specs.append(
            {
                "index": index,
                "model": model,
                "image": image,
                "model_version_id": version_id,
            }
        )
    return specs


def _warmup_specs(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Select only each model's initial warm version for cache warm-up."""
    seen = set()
    warmups = []
    for spec in specs:
        model = spec["model"]
        key = (model.get("model_id"), model["model_version_id"])
        if key in seen:
            continue
        seen.add(key)
        warmups.append(spec)
    return warmups


def _proc_cpu_seconds(pid: int) -> float:
    stat = Path(f"/proc/{pid}/stat").read_text()
    fields = stat[stat.rfind(")") + 2 :].split()
    ticks = os.sysconf("SC_CLK_TCK")
    return (int(fields[11]) + int(fields[12])) / ticks


def _proc_rss_bytes(pid: int) -> int:
    fields = Path(f"/proc/{pid}/statm").read_text().split()
    return int(fields[1]) * os.sysconf("SC_PAGE_SIZE")


def _child_resource_usage() -> tuple[float, int]:
    try:
        import resource
    except ImportError:  # pragma: no cover - non-POSIX fallback
        return 0.0, 0
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    peak_rss = usage.ru_maxrss * 1024 if os.name == "posix" else usage.ru_maxrss
    return usage.ru_utime + usage.ru_stime, int(peak_rss)


class ProcessResourceTracker:
    """Sample registered processes without adding a runtime dependency."""

    def __init__(self) -> None:
        self._pids: set[int] = set()
        self._last_cpu: dict[int, float] = {}
        self._sampled_cpu_seconds = 0.0
        self._current_rss_bytes = 0
        self._peak_rss_bytes = 0
        self._child_cpu_origin, _ = _child_resource_usage()

    def register(self, process: Any) -> None:
        self._pids.add(int(process.pid))

    def unregister(self, process: Any) -> None:
        pid = int(process.pid)
        self._pids.discard(pid)
        self._last_cpu.pop(pid, None)

    def sample(self) -> None:
        current_rss = 0
        for pid in tuple(self._pids):
            try:
                cpu_seconds = _proc_cpu_seconds(pid)
                rss_bytes = _proc_rss_bytes(pid)
            except (OSError, ValueError, IndexError):
                continue
            previous = self._last_cpu.get(pid)
            if previous is not None:
                self._sampled_cpu_seconds += max(0.0, cpu_seconds - previous)
            self._last_cpu[pid] = cpu_seconds
            current_rss += rss_bytes
        self._current_rss_bytes = current_rss
        self._peak_rss_bytes = max(self._peak_rss_bytes, current_rss)

    def snapshot(self) -> dict[str, float | int]:
        self.sample()
        child_cpu, _ = _child_resource_usage()
        return {
            "sampled_rss_bytes": self._current_rss_bytes,
            "sampled_peak_rss_bytes": self._peak_rss_bytes,
            "sampled_cpu_seconds": round(self._sampled_cpu_seconds, 6),
            "child_cpu_seconds": round(max(0.0, child_cpu - self._child_cpu_origin), 6),
            # ru_maxrss is a lifetime high-water mark, so it cannot be attributed
            # to this repetition. Report only this run's sampled process peak.
            "child_peak_rss_bytes": self._peak_rss_bytes,
        }


async def _resource_loop(tracker: ProcessResourceTracker, stop: asyncio.Event) -> None:
    while not stop.is_set():
        tracker.sample()
        await asyncio.sleep(0.05)


def _cpu_model() -> str:
    try:
        lines = Path("/proc/cpuinfo").read_text().splitlines()
    except OSError:
        return "unknown"
    return next(
        (line.split(":", 1)[1].strip() for line in lines if line.startswith("model name")),
        "unknown",
    )


def _report_metadata(args: argparse.Namespace, workload: dict[str, Any]) -> dict[str, Any]:
    models = workload["models"]
    images = workload["images"]
    return {
        "measured_at_utc": datetime.now(UTC).isoformat(),
        "host": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
        },
        "cpu_model": _cpu_model(),
        "python": platform.python_version(),
        "onnxruntime": ort.__version__,
        "model_sha256": models[0]["sha256"] if len(models) == 1 else None,
        "image_sha256": images[0]["sha256"] if len(images) == 1 else None,
        "models": [
            {
                "model_id": item["model_id"],
                "model_version": item["model_version"],
                "model_version_id": item["model_version_id"],
                "sha256": item["sha256"],
            }
            for item in models
        ],
        "image_sha256_values": [item["sha256"] for item in images],
        "workload_model_count": len(models),
        "workload_image_count": len(images),
        "offered_requests_per_second": args.rate,
        "concurrency_limit": args.concurrency,
        "tolerance": args.tolerance,
        "churn_every": getattr(args, "churn_every", 0),
        "measurement_boundary": (
            "client admission to runtime call terminal response; backend storage, durable queue, "
            "and result persistence are not included"
        ),
        "production_rollout_gate": (
            "blocked pending approved real workload, normal worker/storage topology, "
            "terminal persistence, and isolated staging acceptance evidence"
        ),
    }


def _churn_summary(specs: list[dict[str, Any]]) -> dict[str, int]:
    current_versions = {}
    distinct_versions = set()
    version_changes = 0
    for spec in specs:
        model = spec["model"]
        model_key = (model.get("model_id"), model["model_version_id"])
        version_id = spec["model_version_id"]
        distinct_versions.add((model_key, version_id))
        if model_key in current_versions and current_versions[model_key] != version_id:
            version_changes += 1
        current_versions[model_key] = version_id
    return {
        "requests": len(specs),
        "distinct_model_versions": len(distinct_versions),
        "version_changes": version_changes,
    }


def _error_details(samples: list[dict]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    examples = []
    for item in samples:
        if item.get("outcome", "success") == "success":
            continue
        code = str(item.get("error_code") or "CALL_FAILED")
        counts[code] = counts.get(code, 0) + 1
        if len(examples) < 20:
            examples.append(
                {
                    "index": item.get("index"),
                    "outcome": item["outcome"],
                    "error_code": code,
                    "total_ms": round(item["total_ms"], 3),
                }
            )
    return {"by_error_code": counts, "examples": examples}


async def _run_once(
    args: argparse.Namespace, workload: dict[str, Any], repetition: int
) -> dict[str, Any]:
    rules = workload["rules"]
    model_bytes = {item["path"]: item["path"].read_bytes() for item in workload["models"]}
    image_bytes = {item["path"]: item["path"].read_bytes() for item in workload["images"]}
    resources = ProcessResourceTracker()
    args.resource_tracker = resources
    cold_specs = _request_specs(workload, args.cold_count, phase="cold", repetition=repetition)
    warm_specs = _request_specs(
        workload,
        args.count,
        phase="warm",
        repetition=repetition,
        churn_every=getattr(args, "churn_every", 0),
    )
    with tempfile.TemporaryDirectory(prefix="crystal-benchmark-") as directory:
        socket_path = Path(directory) / "runtime.sock"
        cache_dir = Path(directory) / "cache"
        environment = dict(os.environ)
        environment.update(
            CRYSTAL_RUNTIME_EXECUTION_PROFILE="cpu",
            CRYSTAL_RUNTIME_PERSISTENT_CACHE_DIR=str(cache_dir),
        )
        server = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "crystal_runtime.cli",
            "--persistent-server",
            "--socket-path",
            str(socket_path),
            env=environment,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        resources.register(server)
        stop_resources = asyncio.Event()
        resource_task = asyncio.create_task(_resource_loop(resources, stop_resources))
        result: dict | None = None
        try:
            for _ in range(100):
                if socket_path.exists():
                    break
                if server.returncode is not None:
                    raise RuntimeError("Persistent server exited during startup")
                await asyncio.sleep(0.05)
            else:
                raise RuntimeError("Persistent server did not create its socket")

            def request(spec: dict[str, Any], accepted_wall: float) -> dict:
                model = spec["model"]
                image = spec["image"]
                return {
                    "request_id": str(uuid.uuid4()),
                    "inspection_id": str(uuid.uuid4()),
                    "model_id": model["model_id"],
                    "model_version_id": spec["model_version_id"],
                    "model_version": model["model_version"],
                    "model_checksum": model["sha256"],
                    "image_checksum": image["sha256"],
                    "model_bytes": base64.b64encode(model_bytes[model["path"]]).decode(),
                    "image_bytes": base64.b64encode(image_bytes[image["path"]]).decode(),
                    "provider": "onnx",
                    "device": "cpu",
                    "options": model["metadata"],
                    "rules": rules,
                    "deadline_ms": (accepted_wall + args.timeout) * 1000,
                }

            async def cli_for_spec(spec: dict[str, Any], accepted_wall: float) -> dict:
                remaining = max(0.0, accepted_wall + args.timeout - time.time())
                return await _cli_call(
                    args,
                    spec["model"]["metadata"],
                    rules,
                    spec["model_version_id"],
                    model=spec["model"],
                    image=spec["image"],
                    timeout_seconds=remaining,
                )

            async def ipc_for_spec(spec: dict[str, Any], accepted_wall: float) -> dict:
                remaining = max(0.0, accepted_wall + args.timeout - time.time())
                return await _ipc_call(socket_path, request(spec, accepted_wall), remaining)

            cli_cold_samples = await _sample(
                lambda index, wall: cli_for_spec(cold_specs[index], wall),
                len(cold_specs),
                args.rate,
                args.concurrency,
                indexed=True,
                timeout=args.timeout,
            )
            ipc_cold_samples = await _sample(
                lambda index, wall: ipc_for_spec(cold_specs[index], wall),
                len(cold_specs),
                args.rate,
                args.concurrency,
                indexed=True,
                timeout=args.timeout,
            )

            # Warm only the initial version for each model. Later churn versions
            # remain uncached so the measured run exercises actual model loads.
            warmup_errors = []
            for spec in _warmup_specs(warm_specs):
                try:
                    await ipc_for_spec(spec, time.time())
                except Exception as exc:
                    warmup_errors.append(
                        {
                            "model_version_id": spec["model_version_id"],
                            "error_code": _error_code(exc),
                        }
                    )

            cli_warm = await _sample(
                lambda index, wall: cli_for_spec(warm_specs[index], wall),
                len(warm_specs),
                args.rate,
                args.concurrency,
                indexed=True,
                timeout=args.timeout,
            )
            ipc_warm = await _sample(
                lambda index, wall: ipc_for_spec(warm_specs[index], wall),
                len(warm_specs),
                args.rate,
                args.concurrency,
                indexed=True,
                timeout=args.timeout,
            )
            parity_mismatches = _parity_mismatches(
                cli_cold_samples, ipc_cold_samples, args.tolerance
            ) + _parity_mismatches(cli_warm, ipc_warm, args.tolerance)
            for samples in (cli_cold_samples, ipc_cold_samples, cli_warm, ipc_warm):
                for index, item in enumerate(samples):
                    item["index"] = index
            result = {
                "repetition": repetition,
                "one_shot": {
                    "cold": _summary(cli_cold_samples, persistent=False),
                    "warm": _summary(cli_warm, persistent=False),
                },
                "persistent": {
                    "cold": _summary(ipc_cold_samples, persistent=True),
                    "warm": _summary(ipc_warm, persistent=True),
                },
                "parity": {
                    "passed": not parity_mismatches,
                    "mismatches": parity_mismatches[:20],
                },
                "model_churn": {
                    "cold": _churn_summary(cold_specs),
                    "warm": _churn_summary(warm_specs),
                },
                "warmup_errors": warmup_errors,
                "errors": {
                    "one_shot_cold": _error_details(cli_cold_samples),
                    "persistent_cold": _error_details(ipc_cold_samples),
                    "one_shot_warm": _error_details(cli_warm),
                    "persistent_warm": _error_details(ipc_warm),
                },
                "resources": resources.snapshot(),
            }
            return result
        finally:
            if server.returncode is None:
                server.terminate()
            try:
                await asyncio.wait_for(server.wait(), timeout=5)
            except TimeoutError:
                server.kill()
                await server.wait()
            stop_resources.set()
            await resource_task
            if result is not None:
                result["resources"] = resources.snapshot()


async def _run(args: argparse.Namespace) -> dict:
    workload = _load_workload(args)
    repetitions = getattr(args, "repetitions", 1)
    runs = [await _run_once(args, workload, repetition) for repetition in range(repetitions)]
    report = _report_metadata(args, workload)
    report["repetition_count"] = repetitions
    report["runs"] = runs
    if repetitions == 1:
        # Preserve the original single-run JSON shape for existing users.
        for key in (
            "one_shot",
            "persistent",
            "parity",
            "model_churn",
            "warmup_errors",
            "errors",
            "resources",
        ):
            report[key] = runs[0][key]
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", type=Path, help="JSON manifest with models and images")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--metadata", type=Path)
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--model-id", default="benchmark-model")
    parser.add_argument("--model-version-id", default="benchmark-version")
    parser.add_argument("--model-version", default="v1")
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--cold-count", type=int, default=10)
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--churn-every", type=int, default=0)
    parser.add_argument("--rate", type=float, default=2.0)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--tolerance", type=float, default=1e-4)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.workload is None:
        missing = [
            option for option in ("model", "image", "metadata") if getattr(args, option) is None
        ]
        if missing:
            parser.error(
                "--workload or the legacy --model, --image, and --metadata flags are required"
            )
    if (
        args.count < 1
        or args.cold_count < 1
        or args.repetitions < 1
        or args.churn_every < 0
        or args.rate <= 0
        or args.concurrency < 1
        or args.timeout <= 0
    ):
        parser.error(
            "count, cold-count, repetitions, rate, concurrency, and timeout must be positive; "
            "churn-every must not be negative"
        )
    report = json.dumps(asyncio.run(_run(args)), indent=2)
    if args.output:
        args.output.write_text(report + "\n")
    print(report)


if __name__ == "__main__":
    main()
