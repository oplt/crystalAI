"""Idempotent inspection event publishing and bounded JPEG previews."""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import os
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import cv2

from crystal_runtime.communication.api_client import APIError
from crystal_runtime.contracts import (
    MAX_PREVIEW_BYTES,
    ImageFrame,
    PipelineResult,
    RuntimeEvent,
    RuntimeEventResponse,
    RuntimeEventResult,
    RuntimeHealth,
)


@contextmanager
def _directory_lock(directory: Path):
    # The durable spool is POSIX-backed; all writers share the same lock.
    import fcntl

    descriptor = os.open(directory / ".lock", os.O_CREAT | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


class EventPublisher:
    """Publish stable event envelopes through an authenticated API client."""

    def __init__(
        self,
        client: Any,
        *,
        camera_id: str | None = None,
        station_id: str | None = None,
        preview_enabled: bool = False,
        preview_max_bytes: int = MAX_PREVIEW_BYTES,
        buffer_dir: str | Path | None = None,
        buffer_limit: int = 1000,
    ) -> None:
        if preview_max_bytes <= 0:
            raise ValueError("preview size limit must be greater than zero")
        self._session_id = uuid4().hex
        self._buffer_lock = threading.Lock()
        self._delivery_failures = 0
        self.client = client
        self.camera_id = camera_id
        self.station_id = station_id
        self.preview_enabled = preview_enabled
        self.preview_max_bytes = preview_max_bytes
        self.buffer_dir = Path(buffer_dir) if buffer_dir is not None else None
        self.buffer_limit = max(1, buffer_limit)
        if self.buffer_dir is not None:
            self.buffer_dir.mkdir(parents=True, exist_ok=True)

    @property
    def delivery_failures(self) -> int:
        return self._delivery_failures

    def publish(self, event: RuntimeEvent | dict[str, Any]) -> RuntimeEventResponse:
        if isinstance(event, dict):
            event = RuntimeEvent.model_validate(event)
        identity = {}
        camera_id = self.camera_id or getattr(self.client, "camera_id", None)
        station_id = self.station_id or getattr(self.client, "station_id", None)
        if event.camera_id is None and camera_id:
            identity["camera_id"] = camera_id
        if event.station_id is None and station_id:
            identity["station_id"] = station_id
        if identity:
            event = event.model_copy(update=identity)
        try:
            response = self.client.publish_event(event)
        except Exception:
            self._delivery_failures += 1
            self._buffer_event(event)
            raise
        if isinstance(response, dict):
            result = RuntimeEventResponse.model_validate(response)
        elif not isinstance(response, RuntimeEventResponse):
            result = RuntimeEventResponse.model_validate(response)
        else:
            result = response
        self.replay_buffered(max_events=1)
        return result

    def _buffer_event(self, event: RuntimeEvent) -> None:
        if self.buffer_dir is None:
            return
        safe_event_id = hashlib.sha256(event.event_id.encode("utf-8")).hexdigest()
        target = self.buffer_dir / f"{safe_event_id}.json"
        payload = json.dumps(event.model_dump(mode="json"), sort_keys=True)
        with self._buffer_lock, _directory_lock(self.buffer_dir):
            for stale in self.buffer_dir.glob(".*.tmp"):
                stale.unlink(missing_ok=True)
            if target.exists():
                if target.read_text(encoding="utf-8") != payload:
                    raise APIError("Buffered event identity has a different payload")
                return
            if len(list(self.buffer_dir.glob("*.json"))) >= self.buffer_limit:
                raise APIError(
                    "Durable event buffer is full; event was not buffered", retryable=True
                )
            temporary = self.buffer_dir / f".{uuid4().hex}.tmp"
            try:
                descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, target)
                descriptor = os.open(self.buffer_dir, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            except OSError as exc:
                if exc.errno == errno.ENOSPC:
                    raise APIError(
                        "Durable event buffer is full; event was not buffered", retryable=True
                    ) from exc
                raise
            finally:
                temporary.unlink(missing_ok=True)

    def spool_snapshot(self, *, now: datetime | None = None) -> dict[str, int | float]:
        """Return bounded backlog, byte and oldest-event age evidence."""
        if self.buffer_dir is None:
            return {"backlog": 0, "bytes": 0, "oldest_age_seconds": 0.0}
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            current = current.replace(tzinfo=UTC)
        with self._buffer_lock, _directory_lock(self.buffer_dir):
            paths = list(self.buffer_dir.glob("*.json"))
            total_bytes = 0
            oldest_age = 0.0
            for path in paths:
                total_bytes += path.stat().st_size
                acquired_at = None
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    value = payload.get("acquired_at")
                    if isinstance(value, str):
                        acquired_at = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except (OSError, TypeError, ValueError, json.JSONDecodeError):
                    acquired_at = None
                if acquired_at is None:
                    acquired_at = datetime.fromtimestamp(path.stat().st_mtime, UTC)
                if acquired_at.tzinfo is None:
                    acquired_at = acquired_at.replace(tzinfo=UTC)
                oldest_age = max(oldest_age, (current - acquired_at).total_seconds())
            return {
                "backlog": len(paths),
                "bytes": total_bytes,
                "oldest_age_seconds": max(0.0, oldest_age),
            }

    def replay_buffered(self, *, max_events: int | None = None) -> int:
        """Replay durable events in stable event-id order."""
        if self.buffer_dir is None:
            return 0
        replayed = 0
        paths = sorted(self.buffer_dir.glob("*.json"))
        for path in paths[:max_events]:
            try:
                event = RuntimeEvent.model_validate_json(path.read_text(encoding="utf-8"))
                response = self.client.publish_event(event)
                if isinstance(response, dict):
                    response = RuntimeEventResponse.model_validate(response)
                if response.status in {"accepted", "duplicate"}:
                    path.unlink(missing_ok=True)
                    replayed += 1
            except Exception:
                self._delivery_failures += 1
                continue
        return replayed

    def encode_preview(self, frame: ImageFrame) -> str:
        """Encode a bounded JPEG without retaining an unbounded preview buffer."""
        return base64.b64encode(self.encode_preview_bytes(frame)).decode("ascii")

    def encode_preview_bytes(self, frame: ImageFrame) -> bytes:
        """Encode a bounded JPEG without an intermediate base64 copy."""
        # Keep original coordinates aligned with detections while fitting the
        # control-plane evidence limit, including high-resolution camera frames.
        for quality in (90, 70, 50, 30, 10):
            ok, encoded = cv2.imencode(".jpg", frame.image, [cv2.IMWRITE_JPEG_QUALITY, quality])
            if not ok:
                raise ValueError("Could not encode frame preview as JPEG")
            content = encoded.tobytes()
            if len(content) <= self.preview_max_bytes:
                return content
        raise ValueError("JPEG preview exceeds the configured size limit")

    def publish_result(
        self,
        result: PipelineResult | dict[str, Any] | RuntimeEventResult,
        *,
        frame_number: int,
        acquired_at: datetime | None = None,
        health: RuntimeHealth,
        event_id: str | None = None,
        rule_evaluation: Any = None,
        inspection_id: str | None = None,
        recipe_version_id: str | None = None,
        model_version_id: str | None = None,
        preview_base64: str | None = None,
        frame: ImageFrame | None = None,
        camera_id: str | None = None,
        station_id: str | None = None,
    ) -> RuntimeEventResponse:
        """Build and publish an event, reusing the supplied id on retries."""
        if acquired_at is None:
            acquired_at = getattr(result, "timestamp", None) or datetime.now(UTC)
        identity = camera_id or self.camera_id or "runtime"
        event_id = (
            event_id
            or hashlib.sha256(f"{identity}:{self._session_id}:{frame_number}".encode()).hexdigest()
        )
        if preview_base64 is None and self.preview_enabled and frame is not None:
            preview_base64 = self.encode_preview(frame)
        event = RuntimeEvent.from_pipeline(
            result,
            event_id=event_id,
            frame_number=frame_number,
            acquired_at=acquired_at,
            health=health,
            rule_evaluation=rule_evaluation,
            inspection_id=inspection_id,
            recipe_version_id=recipe_version_id,
            model_version_id=model_version_id,
            preview_base64=preview_base64,
            camera_id=camera_id or self.camera_id,
            station_id=station_id or self.station_id,
        )
        return self.publish(event)


RuntimeEventPublisher = EventPublisher
InspectionEventPublisher = EventPublisher

__all__ = ["EventPublisher", "InspectionEventPublisher", "RuntimeEventPublisher"]
