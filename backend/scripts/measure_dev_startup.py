"""Measure lightweight local development startup using the existing Make target."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
HTTP_OK_MIN = 200
HTTP_OK_MAX = 300


def http_ready(url: str, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            parsed = urlsplit(url)
            connection = HTTPConnection(
                parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=2
            )
            connection.request("GET", parsed.path or "/")
            response = connection.getresponse()
            status = response.status
            connection.close()
            if HTTP_OK_MIN <= status < HTTP_OK_MAX:
                return True
        except Exception:
            time.sleep(0.2)
    return False


def timed_http_ready(url: str, timeout_seconds: float) -> tuple[bool, float]:
    started = time.monotonic()
    ready = http_ready(url, timeout_seconds)
    return ready, round(time.monotonic() - started, 3)


def owned_processes() -> list[tuple[int, int, str]]:
    processes: list[tuple[int, int, str]] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            cwd = (entry / "cwd").resolve()
            if cwd != ROOT:
                continue
            stat = (entry / "stat").read_text().rsplit(")", 1)[1].split()
            ppid = int(stat[1])
            statm = (entry / "statm").read_text().split()
            rss_pages = int(statm[1]) if len(statm) > 1 else 0
            page_size = os.sysconf("SC_PAGE_SIZE")
            cmdline = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            processes.append((int(entry.name), ppid, f"{rss_pages * page_size}|{cmdline.strip()}"))
        except (OSError, ValueError, IndexError):
            continue
    return processes


def compose_containers() -> list[str]:
    docker = shutil.which("docker")
    if docker is None:
        return []
    try:
        result = subprocess.run(  # noqa: S603
            [
                docker,
                "compose",
                "--project-directory",
                str(ROOT),
                "-f",
                str(ROOT / "infra" / "docker-compose.yml"),
                "ps",
                "--services",
                "--status",
                "running",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return sorted(line for line in result.stdout.splitlines() if line)
    except (OSError, subprocess.SubprocessError):
        return []


def main() -> int:
    if shutil.which("systemd-run") is None:
        print(json.dumps({"error": "systemd user services unavailable"}))  # noqa: T201
        return 2
    target = os.environ.get("DEV_BENCHMARK_TARGET", "dev")
    if target not in {"dev", "dev-full"}:
        print(json.dumps({"error": "DEV_BENCHMARK_TARGET must be dev or dev-full"}))  # noqa: T201
        return 2
    make = shutil.which("make")
    if make is None:
        return 2
    subprocess.run([make, "dev-stop"], cwd=ROOT, check=False, timeout=30)  # noqa: S603
    started = time.monotonic()
    process = subprocess.Popen(  # noqa: S603
        [make, target],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    backend_port = os.environ.get("BACKEND_PORT", "8000")
    frontend_port = os.environ.get("FRONTEND_PORT", "5173")
    backend_ready, backend_time = timed_http_ready(
        f"http://127.0.0.1:{backend_port}/health/ready",
        120,
    )
    frontend_ready, frontend_time = timed_http_ready(
        f"http://127.0.0.1:{frontend_port}/",
        120,
    )
    elapsed = time.monotonic() - started
    settle_seconds = float(os.environ.get("DEV_BENCHMARK_SETTLE_SECONDS", "10"))
    if settle_seconds > 0:
        time.sleep(settle_seconds)
    processes = owned_processes()
    containers = compose_containers()
    result = {
        "target": target,
        "wall_clock_seconds": round(elapsed, 3),
        "backend_ready": backend_ready,
        "frontend_ready": frontend_ready,
        "backend_ready_seconds": backend_time if backend_ready else None,
        "frontend_ready_seconds": frontend_time if frontend_ready else None,
        "owned_process_count": len(processes),
        "owned_rss_bytes": sum(int(item[2].split("|", 1)[0]) for item in processes),
        "running_containers": containers,
        "running_container_count": len(containers),
    }
    subprocess.run([make, "dev-stop"], cwd=ROOT, check=False, timeout=30)  # noqa: S603
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
    print(json.dumps(result, indent=2))  # noqa: T201
    return 0 if backend_ready and frontend_ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
