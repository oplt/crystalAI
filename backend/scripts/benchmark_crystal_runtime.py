"""Run a hardware-independent representative Crystal runtime benchmark.

Usage:
  backend/.venv/bin/python backend/scripts/benchmark_crystal_runtime.py

The script requires the standalone runtime executable and produces p50/p95/p99
latency measurements. It never claims GPU or industrial readiness.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path

import cv2  # type: ignore[import-not-found]
import numpy as np


def percentile(values: list[float], percentile_value: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(
        len(ordered) - 1,
        round((percentile_value / 100.0) * (len(ordered) - 1)),
    )
    return ordered[index]


def main() -> int:
    image = np.full((480, 640, 3), 128, dtype=np.uint8)
    cv2.rectangle(image, (180, 140), (460, 340), (255, 255, 255), -1)
    latencies: list[float] = []
    with tempfile.TemporaryDirectory(prefix="crystal-benchmark-") as directory:
        image_path = Path(directory) / "sample.png"
        cv2.imwrite(str(image_path), image)
        for _ in range(30):
            started = time.perf_counter()
            completed = subprocess.run(  # noqa: S603
                [  # noqa: S607
                    "crystal-runtime",
                    "--image",
                    str(image_path),
                    "--provider",
                    "mock",
                    "--contract-version",
                    "1.0",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if completed.returncode != 0:
                print(json.dumps({"status": "error", "error": completed.stderr[-500:]}))  # noqa: T201
                return 1
            latencies.append(elapsed_ms)
    print(  # noqa: T201
        json.dumps(
            {
                "status": "measured",
                "provider": "mock",
                "hardware": "host",
                "samples": len(latencies),
                "p50_ms": round(percentile(latencies, 50), 3),
                "p95_ms": round(percentile(latencies, 95), 3),
                "p99_ms": round(percentile(latencies, 99), 3),
                "production_claim": "none",
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
