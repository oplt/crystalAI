"""Real-stack seeded picking benchmark; reports only completed backend runs."""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import time
from datetime import datetime
from typing import Any
from uuid import uuid4

from crystal_robotics.backend_client import RoboticsBackendClient

SCENE_ID = "panda_table_pick_v1"
STACK_VERSION = "ros_jazzy_gazebo_harmonic_moveit2"
TERMINAL_STATUSES = frozenset({"cancelled", "failed", "succeeded"})


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Backend benchmark timestamps must be timezone-aware.")
    return parsed


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


def _run_latency_ms(job: dict[str, Any]) -> float | None:
    result = job.get("simulation_result") or {}
    duration = result.get("duration_ms")
    if isinstance(duration, (float, int)):
        return float(duration)
    evidence = job.get("evidence") or []
    if evidence and evidence[-1].get("stage") == "succeeded":
        duration = evidence[-1].get("duration_ms")
        if isinstance(duration, (float, int)):
            return float(duration)
    if not job.get("completed_at"):
        return None
    created = _timestamp(job["created_at"])
    completed = _timestamp(job["completed_at"])
    return max(0.0, (completed - created).total_seconds() * 1000)


def summarize_runs(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [job for job in jobs if job.get("status") in TERMINAL_STATUSES]
    latencies = [latency for job in completed if (latency := _run_latency_ms(job)) is not None]
    successes = sum(job.get("status") == "succeeded" for job in completed)
    return {
        "scene_id": SCENE_ID,
        "expected_stack_profile": STACK_VERSION,
        "stack_versions": sorted(
            {
                result["stack_version"]
                for job in jobs
                if (result := job.get("simulation_result"))
                and isinstance(result.get("stack_version"), str)
            }
        ),
        "requested_runs": len(jobs),
        "completed_runs": len(completed),
        "succeeded_runs": successes,
        "failed_runs": sum(job.get("status") == "failed" for job in completed),
        "cancelled_runs": sum(job.get("status") == "cancelled" for job in completed),
        "success_rate": successes / len(completed) if completed else None,
        "latency_median_ms": statistics.median(latencies) if latencies else None,
        "latency_p95_ms": _percentile(latencies, 0.95),
        "runs": [
            {
                "job_id": job["id"],
                "seed": job["input"]["simulation_seed"],
                "status": job["status"],
                "stack_version": (job.get("simulation_result") or {}).get("stack_version"),
                "latency_ms": _run_latency_ms(job),
                "evidence": job.get("evidence", []),
            }
            for job in jobs
        ],
    }


def run_benchmark(
    *,
    api: RoboticsBackendClient,
    configuration_id: str,
    runs: int,
    seed_start: int,
    timeout_seconds: float,
    poll_seconds: float,
) -> dict[str, Any]:
    jobs = [
        api.create_job(
            {
                "configuration_id": configuration_id,
                "task": "simulation_pick",
                "simulation_frame_id": f"pick-{uuid4()}",
                "object_label": "crystal_asymmetric_pyramid_v1",
                "simulation_scene_id": SCENE_ID,
                "simulation_seed": seed_start + index,
                "timeout_seconds": timeout_seconds,
            }
        )
        for index in range(runs)
    ]
    deadline = time.monotonic() + timeout_seconds * runs + 60
    latest = {job["id"]: job for job in jobs}
    result_loaded: set[str] = set()
    while time.monotonic() < deadline:
        for job_id in latest:
            latest[job_id] = api.get_job(job_id)
            if latest[job_id].get("status") == "succeeded" and job_id not in result_loaded:
                result = api.get_job_result(job_id)
                latest[job_id]["simulation_result"] = result["result"]
                result_loaded.add(job_id)
        if all(job.get("status") in TERMINAL_STATUSES for job in latest.values()):
            break
        time.sleep(poll_seconds)
    report = summarize_runs(list(latest.values()))
    report["configuration_id"] = configuration_id
    report["seed_range"] = [seed_start, seed_start + runs - 1]
    report["complete"] = report["completed_runs"] == runs
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration-id", required=True)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--seed-start", type=int, default=0)
    parser.add_argument("--timeout-seconds", type=float, default=90)
    parser.add_argument("--poll-seconds", type=float, default=1.0)
    parser.add_argument("--output")
    args = parser.parse_args()
    if not 1 <= args.runs <= 100:
        parser.error("--runs must be between 1 and 100.")
    if args.seed_start < 0 or args.seed_start + args.runs - 1 > 2**32 - 1:
        parser.error("The requested seed range is outside the supported uint32 range.")
    api_base_url = os.environ.get("CRYSTAL_ROBOTICS_API_BASE_URL", "")
    access_token = os.environ.get("CRYSTAL_ROBOTICS_API_TOKEN", "")
    if not api_base_url or not access_token:
        parser.error("Set CRYSTAL_ROBOTICS_API_BASE_URL and CRYSTAL_ROBOTICS_API_TOKEN.")
    report = run_benchmark(
        api=RoboticsBackendClient(api_base_url, access_token),
        configuration_id=args.configuration_id,
        runs=args.runs,
        seed_start=args.seed_start,
        timeout_seconds=args.timeout_seconds,
        poll_seconds=args.poll_seconds,
    )
    output = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as destination:
            destination.write(output + "\n")
    print(output)
    if not report["complete"]:
        raise SystemExit("Simulation benchmark timed out before every run became terminal.")


if __name__ == "__main__":
    main()
