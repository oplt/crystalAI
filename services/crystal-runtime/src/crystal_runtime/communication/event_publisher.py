"""Idempotent inspection event publishing and bounded JPEG previews."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2

from crystal_runtime.contracts import (
    MAX_PREVIEW_BYTES,
    ImageFrame,
    PipelineResult,
    RuntimeEvent,
    RuntimeEventResponse,
    RuntimeEventResult,
    RuntimeHealth,
)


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
        self.client = client
        self.camera_id = camera_id
        self.station_id = station_id
        self.preview_enabled = preview_enabled
        self.preview_max_bytes = preview_max_bytes
        self.buffer_dir = Path(buffer_dir) if buffer_dir is not None else None
        self.buffer_limit = max(1, buffer_limit)
        if self.buffer_dir is not None:
            self.buffer_dir.mkdir(parents=True, exist_ok=True)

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
            self._buffer_event(event)
            raise
        if isinstance(response, dict):
            result = RuntimeEventResponse.model_validate(response)
        elif not isinstance(response, RuntimeEventResponse):
            result = RuntimeEventResponse.model_validate(response)
        else:
            result = response
        self.replay_buffered()
        return result

    def _buffer_event(self, event: RuntimeEvent) -> None:
        if self.buffer_dir is None:
            return
        files = sorted(self.buffer_dir.glob("*.json"))
        if len(files) >= self.buffer_limit:
            files[0].unlink(missing_ok=True)
        safe_event_id = hashlib.sha256(event.event_id.encode("utf-8")).hexdigest()
        target = self.buffer_dir / f"{safe_event_id}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(event.model_dump(mode="json"), sort_keys=True),
            encoding="utf-8",
        )

    def replay_buffered(self) -> int:
        """Replay durable events in stable event-id order."""
        if self.buffer_dir is None:
            return 0
        replayed = 0
        for path in sorted(self.buffer_dir.glob("*.json")):
            try:
                event = RuntimeEvent.model_validate_json(path.read_text(encoding="utf-8"))
                response = self.client.publish_event(event)
                if isinstance(response, dict):
                    response = RuntimeEventResponse.model_validate(response)
                if response.status in {"accepted", "duplicate"}:
                    path.unlink(missing_ok=True)
                    replayed += 1
            except Exception:
                continue
        return replayed

    def encode_preview(self, frame: ImageFrame) -> str:
        """Encode a bounded JPEG without retaining an unbounded preview buffer."""
        ok, encoded = cv2.imencode(".jpg", frame.image)
        if not ok:
            raise ValueError("Could not encode frame preview as JPEG")
        content = encoded.tobytes()
        if len(content) > self.preview_max_bytes:
            raise ValueError("JPEG preview exceeds the configured size limit")
        return base64.b64encode(content).decode("ascii")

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
        event_id = event_id or f"{camera_id or self.camera_id or 'runtime'}:{frame_number}"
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
