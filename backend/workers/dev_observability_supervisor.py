"""Dedicated local Docker Compose supervisor for development observability."""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
import signal
import subprocess
import time
from pathlib import Path

import redis

from backend.core.config import settings
from backend.core.dev_services import ALLOWED_SERVICES, COMMAND_CHANNEL, STATUS_PREFIX

logger = logging.getLogger(__name__)
RECONCILE_INTERVAL_SECONDS = 2


class DevObservabilitySupervisor:
    def __init__(self) -> None:
        self.root = Path(__file__).resolve().parents[2]
        self.compose_file = self.root / "infra" / "docker-compose.yml"
        self.stop_requested = False

    def _redis(self) -> redis.Redis:
        return redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)

    def _status_key(self, service: str) -> str:
        return f"{STATUS_PREFIX}{service}"

    def _set_status(self, service: str, status: str) -> None:
        client = self._redis()
        try:
            client.set(
                self._status_key(service),
                json.dumps({"status": status}),
                ex=300,
            )
        finally:
            client.close()

    def status(self, service: str) -> str:
        if service not in ALLOWED_SERVICES:
            raise ValueError("Unknown observability service")
        client = self._redis()
        try:
            payload = client.get(self._status_key(service))
        finally:
            client.close()
        if payload:
            try:
                cached = json.loads(payload).get("status")
                if cached in {"starting", "healthy", "stopping", "error"}:
                    return cached
            except (TypeError, ValueError, AttributeError):
                pass
        return self._compose_status(service)

    def _compose_base(self) -> list[str]:
        docker = shutil.which("docker")
        if docker is None:
            raise RuntimeError("Docker is required")
        command = [
            docker,
            "compose",
            "--project-directory",
            str(self.root),
            "-f",
            str(self.compose_file),
        ]
        env_file = self.root / "infra" / ".env"
        if env_file.is_file():
            command.extend(["--env-file", str(env_file)])
        return command

    def _compose_status(self, service: str) -> str:
        if service not in ALLOWED_SERVICES:
            raise ValueError("Unknown observability service")
        try:
            base = self._compose_base()
            running = subprocess.run(  # noqa: S603
                [*base, "ps", "--status", "running", "-q", service],
                cwd=self.root,
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if not running.stdout.strip():
                return "stopped"
            docker = shutil.which("docker")
            if docker is None:
                return "error"
            inspect = subprocess.run(  # noqa: S603
                [docker, "inspect", running.stdout.strip().splitlines()[0]],
                cwd=self.root,
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            state = json.loads(inspect.stdout)
            health = state[0].get("State", {}).get("Health", {}).get("Status")
            return "healthy" if health in {None, "healthy"} else "error"
        except (
            OSError,
            subprocess.SubprocessError,
            json.JSONDecodeError,
            IndexError,
            RuntimeError,
        ):
            return "error"

    def _compose_action(self, action: str, services: tuple[str, ...]) -> None:
        base = self._compose_base()
        if action == "start":
            args = [*base, "up", "-d", "--wait", "--wait-timeout", "90", *services]
        elif action == "stop":
            args = [*base, "stop", *services]
        else:
            raise ValueError("Unknown Compose action")
        subprocess.run(  # noqa: S603
            args,
            cwd=self.root,
            check=True,
            capture_output=True,
            text=True,
            timeout=105,
        )

    def start(self, service: str) -> str:
        if service not in ALLOWED_SERVICES:
            raise ValueError("Unknown observability service")
        if self._compose_status(service) == "healthy":
            self._set_status(service, "healthy")
            return "healthy"
        self._set_status(service, "starting")
        try:
            if service == "grafana":
                self._compose_action("start", ("prometheus", "tempo"))
                self._compose_action("start", ("grafana",))
            else:
                self._compose_action("start", (service,))
            status = self._compose_status(service)
            if status != "healthy":
                status = "error"
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            logger.warning("Observability start failed service=%s error=%s", service, exc)
            status = "error"
        self._set_status(service, status)
        return status

    def stop(self, service: str) -> str:
        if service not in ALLOWED_SERVICES:
            raise ValueError("Unknown observability service")
        if service in {"prometheus", "tempo"}:
            grafana_status = self._compose_status("grafana")
            if grafana_status == "healthy":
                self._set_status(service, "healthy")
                return "healthy"
        if self._compose_status(service) == "stopped":
            self._set_status(service, "stopped")
            return "stopped"
        self._set_status(service, "stopping")
        try:
            self._compose_action("stop", (service,))
            status = self._compose_status(service)
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            logger.warning("Observability stop failed service=%s error=%s", service, exc)
            status = "error"
        self._set_status(service, status)
        return status

    def reconcile(self) -> None:
        for service in ALLOWED_SERVICES:
            status = self._compose_status(service)
            if status in {"healthy", "stopped", "error"}:
                client = self._redis()
                try:
                    current = client.get(self._status_key(service))
                    preserve = False
                    if current:
                        with contextlib.suppress(TypeError, ValueError, AttributeError):
                            preserve = json.loads(current).get("status") in {
                                "starting",
                                "stopping",
                            }
                    if not preserve:
                        self._set_status(service, status)
                except (TypeError, ValueError, AttributeError):
                    self._set_status(service, status)
                finally:
                    client.close()

    def run(self) -> None:  # noqa: C901,PLR0912
        if settings.APP_ENV.lower() not in {"dev", "development", "local"}:
            raise SystemExit("Observability supervisor requires a local development environment")
        docker_available = shutil.which("docker") is not None
        if not docker_available:
            logger.warning("Observability supervisor disabled: Docker unavailable")
        pubsub = self._redis().pubsub()
        pubsub.subscribe(COMMAND_CHANNEL)
        last_reconcile = time.monotonic()
        if settings.DEV_SERVICES_ENABLED and docker_available:
            self.reconcile()
        try:
            while not self.stop_requested:
                message = pubsub.get_message(ignore_subscribe_messages=True, timeout=1)
                if message and message.get("data"):
                    data = message["data"]
                    if isinstance(data, bytes):
                        data = data.decode()
                    try:
                        command = json.loads(data)
                        service = command.get("service")
                        action = command.get("action")
                        if not settings.DEV_SERVICES_ENABLED or not docker_available:
                            continue
                        if service not in ALLOWED_SERVICES:
                            continue
                        if action == "start":
                            self.start(service)
                        elif action == "stop":
                            self.stop(service)
                    except (json.JSONDecodeError, AttributeError, ValueError):
                        continue
                if (
                    settings.DEV_SERVICES_ENABLED
                    and docker_available
                    and time.monotonic() - last_reconcile >= RECONCILE_INTERVAL_SECONDS
                ):
                    self.reconcile()
                    last_reconcile = time.monotonic()
                time.sleep(0.05)
        finally:
            pubsub.close()


def main() -> None:
    supervisor = DevObservabilitySupervisor()
    signal.signal(
        signal.SIGTERM, lambda _signum, _frame: setattr(supervisor, "stop_requested", True)
    )
    signal.signal(
        signal.SIGINT, lambda _signum, _frame: setattr(supervisor, "stop_requested", True)
    )
    supervisor.run()


if __name__ == "__main__":
    main()
