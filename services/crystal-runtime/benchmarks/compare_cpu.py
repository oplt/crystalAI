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


async def _cli_call(
    args: argparse.Namespace, metadata: dict, rules: list, model_version_id: str
) -> dict:
    command = [
        sys.executable,
        "-m",
        "crystal_runtime.cli",
        "--image",
        str(args.image),
        "--model",
        str(args.model),
        "--provider",
        "onnx",
        "--execution-profile",
        "cpu",
        "--model-id",
        args.model_id,
        "--model-version",
        args.model_version,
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
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=args.timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    if process.returncode != 0:
        raise RuntimeError(f"One-shot inference failed: {stderr.decode()[-500:]}")
    return json.loads(stdout)


async def _ipc_call(socket_path: Path, request: dict, timeout: float) -> dict:
    reader, writer = await asyncio.wait_for(
        asyncio.open_unix_connection(str(socket_path)), timeout=timeout
    )
    try:
        payload = json.dumps(request, separators=(",", ":")).encode()
        writer.write(struct.pack("!I", len(payload)) + payload)
        await asyncio.wait_for(writer.drain(), timeout=timeout)
        header = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
        size = struct.unpack("!I", header)[0]
        if size > 64 * 1024 * 1024:
            raise RuntimeError("Persistent response exceeded the IPC limit")
        result = json.loads(await asyncio.wait_for(reader.readexactly(size), timeout=timeout))
        if not result.get("accepted") or result.get("error_code"):
            raise RuntimeError(f"Persistent inference failed: {result.get('error_code')}")
        return result
    finally:
        writer.close()
        await writer.wait_closed()


def _assert_parity(cli: dict, ipc: dict, tolerance: float) -> None:
    if (
        cli["model_id"] != ipc["model_id"]
        or cli["model_version"] != ipc["model_version"]
        or cli["model_version_id"] != ipc["model_version_id"]
    ):
        raise RuntimeError("One-shot and persistent model lineage differ")
    for key in ("execution_provider", "onnxruntime_version", "device"):
        if cli["runtime"].get(key) != ipc["lineage"].get(key):
            raise RuntimeError(f"One-shot and persistent {key} differ")
    cli_decision = cli.get("rule_evaluation", {}).get("decision", "PASS")
    if cli_decision != ipc["rule_evaluation"]["decision"]:
        raise RuntimeError("One-shot and persistent decisions differ")
    left, right = cli["detections"], ipc["detections"]
    if len(left) != len(right):
        raise RuntimeError("One-shot and persistent detection counts differ")
    for a, b in zip(left, right, strict=True):
        if a["class_id"] != b["class_id"] or a["class_name"] != b["class_name"]:
            raise RuntimeError("One-shot and persistent classes differ")
        for key in ("confidence",):
            if abs(a[key] - b[key]) > tolerance:
                raise RuntimeError(f"One-shot and persistent {key} differ")
        if any(abs(x - y) > tolerance for x, y in zip(a["bbox"], b["bbox"], strict=True)):
            raise RuntimeError("One-shot and persistent boxes differ")


async def _sample(call, count: int, rate: float, concurrency: int) -> list[dict]:
    gate = asyncio.Semaphore(concurrency)
    origin = time.perf_counter()

    async def one(index: int) -> dict:
        due = origin + index / rate
        await asyncio.sleep(max(0.0, due - time.perf_counter()))
        queued = time.perf_counter()
        async with gate:
            started = time.perf_counter()
            payload = await call()
            ended = time.perf_counter()
        return {
            "total_ms": (ended - queued) * 1000,
            "client_queue_ms": (started - queued) * 1000,
            "completed_at_s": ended - origin,
            "payload": payload,
        }

    return await asyncio.gather(*(one(index) for index in range(count)))


def _summary(samples: list[dict], *, persistent: bool) -> dict:
    result = {
        "count": len(samples),
        "completed_requests_per_second": round(
            len(samples) / max(item["completed_at_s"] for item in samples), 3
        ),
        "end_to_end_ms": _percentiles([item["total_ms"] for item in samples]),
        "client_queue_ms": _percentiles([item["client_queue_ms"] for item in samples]),
    }
    if persistent:
        for field in ("inference_time_ms", "session_wait_ms", "inference_queue_ms"):
            result[field] = _percentiles([item["payload"][field] for item in samples])
    else:
        result["inference_time_ms"] = _percentiles(
            [item["payload"]["inference_time_ms"] for item in samples]
        )
    return result


async def _run(args: argparse.Namespace) -> dict:
    metadata = json.loads(args.metadata.read_text())
    if "fixtures" in metadata:
        metadata = next(
            item["metadata"] for item in metadata["fixtures"] if item["file"] == args.model.name
        )
    rules = json.loads(args.rules.read_text()) if args.rules else []
    model_bytes, image_bytes = args.model.read_bytes(), args.image.read_bytes()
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
        try:
            for _ in range(100):
                if socket_path.exists():
                    break
                if server.returncode is not None:
                    raise RuntimeError("Persistent server exited during startup")
                await asyncio.sleep(0.05)
            else:
                raise RuntimeError("Persistent server did not create its socket")

            def request(model_version_id: str) -> dict:
                return {
                    "request_id": str(uuid.uuid4()),
                    "inspection_id": str(uuid.uuid4()),
                    "model_id": args.model_id,
                    "model_version_id": model_version_id,
                    "model_version": args.model_version,
                    "model_checksum": hashlib.sha256(model_bytes).hexdigest(),
                    "image_checksum": hashlib.sha256(image_bytes).hexdigest(),
                    "model_bytes": base64.b64encode(model_bytes).decode(),
                    "image_bytes": base64.b64encode(image_bytes).decode(),
                    "provider": "onnx",
                    "device": "cpu",
                    "options": metadata,
                    "rules": rules,
                    "deadline_ms": (time.time() + args.timeout) * 1000,
                }

            cli_cold_index = 0
            ipc_cold_index = 0

            def cli_cold():
                nonlocal cli_cold_index
                version_id = f"{args.model_version_id}-cold-{cli_cold_index}"
                cli_cold_index += 1
                return _cli_call(args, metadata, rules, version_id)

            def ipc_cold():
                nonlocal ipc_cold_index
                version_id = f"{args.model_version_id}-cold-{ipc_cold_index}"
                ipc_cold_index += 1
                return _ipc_call(socket_path, request(version_id), args.timeout)

            warm_version_id = f"{args.model_version_id}-cold-{args.cold_count - 1}"

            def cli():
                return _cli_call(args, metadata, rules, warm_version_id)

            def ipc():
                return _ipc_call(socket_path, request(warm_version_id), args.timeout)

            cli_cold_samples = await _sample(cli_cold, args.cold_count, args.rate, args.concurrency)
            ipc_cold_samples = await _sample(ipc_cold, args.cold_count, args.rate, args.concurrency)
            for left, right in zip(cli_cold_samples, ipc_cold_samples, strict=True):
                _assert_parity(left["payload"], right["payload"], args.tolerance)
            cli_warm = await _sample(cli, args.count, args.rate, args.concurrency)
            ipc_warm = await _sample(ipc, args.count, args.rate, args.concurrency)
            for left, right in zip(cli_warm, ipc_warm, strict=True):
                _assert_parity(left["payload"], right["payload"], args.tolerance)
            return {
                "measured_at_utc": datetime.now(UTC).isoformat(),
                "host": {
                    "system": platform.system(),
                    "release": platform.release(),
                    "machine": platform.machine(),
                },
                "cpu_model": next(
                    (
                        line.split(":", 1)[1].strip()
                        for line in Path("/proc/cpuinfo").read_text().splitlines()
                        if line.startswith("model name")
                    ),
                    "unknown",
                ),
                "python": platform.python_version(),
                "onnxruntime": ort.__version__,
                "model_sha256": hashlib.sha256(model_bytes).hexdigest(),
                "image_sha256": hashlib.sha256(image_bytes).hexdigest(),
                "offered_requests_per_second": args.rate,
                "concurrency_limit": args.concurrency,
                "tolerance": args.tolerance,
                "one_shot": {
                    "cold": _summary(cli_cold_samples, persistent=False),
                    "warm": _summary(cli_warm, persistent=False),
                },
                "persistent": {
                    "cold": _summary(ipc_cold_samples, persistent=True),
                    "warm": _summary(ipc_warm, persistent=True),
                },
            }
        finally:
            if server.returncode is None:
                server.terminate()
            try:
                await asyncio.wait_for(server.wait(), timeout=5)
            except TimeoutError:
                server.kill()
                await server.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--model-id", default="benchmark-model")
    parser.add_argument("--model-version-id", default="benchmark-version")
    parser.add_argument("--model-version", default="v1")
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--cold-count", type=int, default=10)
    parser.add_argument("--rate", type=float, default=2.0)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--tolerance", type=float, default=1e-4)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if (
        args.count < 1
        or args.cold_count < 1
        or args.rate <= 0
        or args.concurrency < 1
        or args.timeout <= 0
    ):
        parser.error("count, cold-count, rate, concurrency, and timeout must be positive")
    report = json.dumps(asyncio.run(_run(args)), indent=2)
    if args.output:
        args.output.write_text(report + "\n")
    print(report)


if __name__ == "__main__":
    main()
