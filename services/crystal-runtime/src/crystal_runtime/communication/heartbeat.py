"""Authenticated runtime heartbeat sending and background loop."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from crystal_runtime.contracts import HeartbeatRequest, RuntimeHealth


class HeartbeatSender:
    """Send health snapshots immediately and at a bounded interval."""

    def __init__(
        self,
        client: Any,
        health: RuntimeHealth | dict[str, Any] | Callable[[], RuntimeHealth | dict[str, Any]],
        interval_seconds: float = 5.0,
        *,
        status: str | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("heartbeat interval must be greater than zero")
        self.client = client
        self._health = health
        self.interval_seconds = interval_seconds
        self.status = status
        self.last_error: Exception | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> RuntimeHealth:
        value = self._health() if callable(self._health) else self._health
        if isinstance(value, RuntimeHealth):
            return value.model_copy(deep=True)
        return RuntimeHealth.model_validate(value)

    def send_once(self) -> Any:
        snapshot = self.snapshot()
        request = HeartbeatRequest(status=self.status or snapshot.status, metrics=snapshot)
        try:
            response = self.client.heartbeat(request)
            self.last_error = None
            return response
        except Exception as exc:
            self.last_error = exc
            raise

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.send_once()
            except Exception:
                # send_once records the error; the next heartbeat remains retryable.
                pass
            self._stop.wait(self.interval_seconds)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="crystal-heartbeat", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()


Heartbeat = HeartbeatSender
HeartbeatPublisher = HeartbeatSender

__all__ = ["Heartbeat", "HeartbeatPublisher", "HeartbeatSender"]
