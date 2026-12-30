"""Secure local supervisor for on-demand development Celery workers."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import redis

from backend.core.cache import get_redis_client
from backend.core.config import settings
from backend.core.dev_services import WORKER_COMMAND_CHANNEL
from backend.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

START_CHANNEL = "crystalai:dev:worker-start"
PROFILE_LOCK_PREFIX = "crystalai:dev:worker-lock:"

PROFILE_QUEUES = {
    "general": ("CELERY_TASK_DEFAULT_QUEUE", "CELERY_EMAIL_QUEUE"),
    "maintenance": ("CELERY_MAINTENANCE_QUEUE",),
    "ai-batch": ("CELERY_AI_BATCH_QUEUE",),
    "crystal-inference": ("CELERY_CRYSTAL_INFERENCE_QUEUE",),
}
RECONCILE_INTERVAL_SECONDS = 2


def _profile_queues(profile: str) -> tuple[str, ...]:
    if profile not in PROFILE_QUEUES:
        raise ValueError("Unknown worker profile")
    return tuple(getattr(settings, name) for name in PROFILE_QUEUES[profile])


def profile_for_queue(queue: str) -> str | None:
    for profile in PROFILE_QUEUES:
        if queue in _profile_queues(profile):
            return profile
    return None


async def signal_worker_start(profile: str) -> None:
    if profile not in PROFILE_QUEUES:
        raise ValueError("Unknown worker profile")
    await get_redis_client().publish(START_CHANNEL, profile)


class DevWorkerSupervisor:
    def __init__(self) -> None:
        self.root = Path(__file__).resolve().parents[2]
        self.running: set[str] = set()
        self.started_at: dict[str, float] = {}
        self.last_busy: dict[str, float] = {}
        self.stop_requested = False

    def _redis(self) -> redis.Redis:
        return redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)

    def _unit_name(self, profile: str) -> str:
        digest = hashlib.sha256(str(self.root).encode()).hexdigest()[:24]
        return f"crystalai-dev-worker-{digest}-{profile}.service"

    def _worker_ready(self, profile: str) -> bool:
        client = self._redis()
        try:
            queues = set(_profile_queues(profile))
            for key in client.scan_iter(match="ga:worker:health:*"):
                payload = client.get(key)
                if isinstance(payload, bytes):
                    payload = payload.decode("utf-8", errors="replace")
                if isinstance(payload, str) and any(queue in payload for queue in queues):
                    return True
            return False
        finally:
            client.close()

    def _lock(self, profile: str) -> bool:
        client = self._redis()
        try:
            return bool(
                client.set(
                    f"{PROFILE_LOCK_PREFIX}{profile}",
                    str(os.getpid()),
                    nx=True,
                    ex=60,
                )
            )
        finally:
            client.close()

    def _unlock(self, profile: str) -> None:
        client = self._redis()
        try:
            client.delete(f"{PROFILE_LOCK_PREFIX}{profile}")
        finally:
            client.close()

    def _refresh_lock(self, profile: str) -> None:
        client = self._redis()
        try:
            client.expire(f"{PROFILE_LOCK_PREFIX}{profile}", 60)
        finally:
            client.close()

    def _unit_active(self, profile: str) -> bool:
        systemctl = shutil.which("systemctl")
        if systemctl is None:
            return False
        result = subprocess.run(  # noqa: S603
            [systemctl, "--user", "is-active", "--quiet", self._unit_name(profile)],
            cwd=self.root,
            check=False,
            timeout=10,
        )
        return result.returncode == 0

    def start(self, profile: str) -> bool:  # noqa: PLR0911
        if profile not in PROFILE_QUEUES:
            return False
        if profile in self.running or self._unit_active(profile):
            self.running.add(profile)
            return profile in self.running
        if not self._lock(profile):
            return False
        unit = self._unit_name(profile)
        python = str(self.root / "backend" / ".venv" / "bin" / "python")
        systemd_run = shutil.which("systemd-run")
        if systemd_run is None:
            self._unlock(profile)
            return False
        command = [
            systemd_run,
            "--user",
            "--unit",
            unit,
            "--collect",
            "--service-type=exec",
            f"--working-directory={self.root}",
            f"--setenv=APP_ENV={settings.APP_ENV}",
            "--setenv=CELERY_TASK_ALWAYS_EAGER=false",
            "--setenv=DEV_WORKER_SUPERVISOR=true",
            "--",
            python,
            "-m",
            "backend.workers.run_worker",
            "--profile",
            profile,
            "--concurrency",
            "1",
        ]
        try:
            subprocess.run(command, cwd=self.root, check=True, timeout=15)  # noqa: S603
        except (OSError, subprocess.SubprocessError) as exc:
            self._unlock(profile)
            logger.warning("Worker start failed profile=%s error=%s", profile, exc)
            return False
        self.running.add(profile)
        self.started_at[profile] = time.monotonic()
        self.last_busy[profile] = time.monotonic()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self._worker_ready(profile):
                return True
            time.sleep(0.5)
        if self._unit_active(profile):
            systemctl = shutil.which("systemctl")
            if systemctl is not None:
                subprocess.run(  # noqa: S603
                    [systemctl, "--user", "stop", unit],
                    cwd=self.root,
                    check=False,
                    timeout=15,
                )
        self.running.discard(profile)
        self._unlock(profile)
        logger.warning("Worker startup timed out profile=%s", profile)
        return False

    def _worker_busy(self, profile: str) -> bool:
        try:
            inspect = celery_app.control.inspect(timeout=1)
            queues = set(_profile_queues(profile))
            for result in (
                inspect.active() or {},
                inspect.reserved() or {},
                inspect.scheduled() or {},
            ):
                for tasks in result.values():
                    for task in tasks:
                        delivery = task.get("delivery_info") or {}
                        if (
                            delivery.get("routing_key") in queues
                            or delivery.get("exchange") in queues
                        ):
                            return True
        except Exception:
            return True
        return False

    def _queue_busy(self, profile: str) -> bool:
        client = self._redis()
        try:
            return any(int(client.llen(queue) or 0) > 0 for queue in _profile_queues(profile))
        finally:
            client.close()

    def stop_if_idle(self, profile: str) -> bool:
        if profile not in self.running:
            return True
        now = time.monotonic()
        if (
            self._worker_ready(profile)
            and not self._worker_busy(profile)
            and not self._queue_busy(profile)
        ):
            if (
                now - self.last_busy.get(profile, self.started_at.get(profile, now))
                >= settings.DEV_WORKER_IDLE_TIMEOUT_SECONDS
            ):
                return self.stop(profile)
        else:
            self.last_busy[profile] = now
        return False

    def stop(self, profile: str) -> bool:
        if profile not in PROFILE_QUEUES:
            raise ValueError("Unknown worker profile")
        unit = self._unit_name(profile)
        systemctl = shutil.which("systemctl")
        if systemctl is None:
            return False
        try:
            subprocess.run(  # noqa: S603
                [systemctl, "--user", "stop", unit],
                cwd=self.root,
                check=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("Worker stop failed profile=%s error=%s", profile, exc)
            return False
        self.running.discard(profile)
        self._unlock(profile)
        return True

    def reconcile(self) -> None:
        if os.environ.get("CELERY_TASK_ALWAYS_EAGER", "false").lower() in {"1", "true", "yes"}:
            return
        for profile in PROFILE_QUEUES:
            if profile in self.running and not self._unit_active(profile):
                self.running.discard(profile)
                self.started_at.pop(profile, None)
                self.last_busy.pop(profile, None)
                self._unlock(profile)
            if self._queue_busy(profile):
                self.start(profile)
            if profile in self.running:
                self._refresh_lock(profile)
        for profile in tuple(self.running):
            self.stop_if_idle(profile)

    def run(self) -> None:  # noqa: C901
        if shutil.which("systemd-run") is None or shutil.which("systemctl") is None:
            raise SystemExit("Worker supervisor requires systemd-run and systemctl")

        pubsub = self._redis().pubsub()
        pubsub.subscribe(START_CHANNEL, WORKER_COMMAND_CHANNEL)
        self.reconcile()
        last_reconcile = time.monotonic()
        try:
            while not self.stop_requested:
                message = pubsub.get_message(ignore_subscribe_messages=True, timeout=1)
                if message and message.get("data"):
                    data = message["data"]
                    if isinstance(data, bytes):
                        data = data.decode()
                    if message.get("channel") in {START_CHANNEL.encode(), START_CHANNEL}:
                        if data in PROFILE_QUEUES:
                            self.start(data)
                        continue
                    try:
                        command = json.loads(data)
                        profile = command.get("profile")
                        action = command.get("action")
                        if profile in PROFILE_QUEUES and action == "start":
                            self.start(profile)
                        elif profile in PROFILE_QUEUES and action == "stop":
                            self.stop(profile)
                    except (json.JSONDecodeError, AttributeError, TypeError):
                        continue
                if time.monotonic() - last_reconcile >= RECONCILE_INTERVAL_SECONDS:
                    self.reconcile()
                    last_reconcile = time.monotonic()
                time.sleep(0.05)
        finally:
            pubsub.close()


def _handle_shutdown(signum: int, frame: object) -> None:
    del signum, frame


def main() -> None:
    supervisor = DevWorkerSupervisor()
    signal.signal(
        signal.SIGTERM, lambda _signum, _frame: setattr(supervisor, "stop_requested", True)
    )
    signal.signal(
        signal.SIGINT, lambda _signum, _frame: setattr(supervisor, "stop_requested", True)
    )
    supervisor.run()


if __name__ == "__main__":
    main()
