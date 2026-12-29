"""Simulation-only acquisition bound to immutable trigger identity, never latest-frame."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from uuid import UUID

import cv2
import numpy as np

from crystal_runtime.industrial.contracts import IndustrialTriggerMessage


class ReplayAcquisition:
    def __init__(self, root: Path, *, max_bytes: int = 8 * 1024 * 1024) -> None:
        self.root = root.resolve()
        self.max_bytes = max_bytes

    def _read(self, name: str) -> bytes:
        path = self.root / name
        if path.is_symlink() or path.resolve().parent != self.root:
            raise ValueError("Invalid replay path")
        with path.open("rb") as stream:
            data = stream.read(self.max_bytes + 1)
        if not data or len(data) > self.max_bytes:
            raise ValueError("Invalid replay object size")
        return data

    def capture(self, trigger: IndustrialTriggerMessage) -> dict:
        # UUIDs alone select objects. Message-supplied filesystem paths are never used.
        identity = str(UUID(trigger.sequence_id))
        manifest = json.loads(self._read(f"{identity}.json"))
        if (manifest["sequence_id"], manifest["product_id"]) != (
            trigger.sequence_id,
            trigger.product_id,
        ):
            raise ValueError("Replay correlation mismatch")
        data = self._read(f"{identity}.frame")
        if hashlib.sha256(data).hexdigest() != manifest["frame_sha256"]:
            raise ValueError("Replay checksum mismatch")
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            raise ValueError("Invalid replay image")
        content_type = manifest["content_type"]
        filename = manifest["filename"]
        if content_type == "image/x-portable-pixmap":
            # Synthetic PPM fixtures use lossless PNG for the existing HTTP upload contract.
            ok, encoded = cv2.imencode(".png", image)
            if not ok:
                raise ValueError("Replay PNG encoding failed")
            data, filename, content_type = encoded.tobytes(), "replay.png", "image/png"
        if content_type not in {"image/png", "image/jpeg"}:
            raise ValueError("Unsupported replay image type")
        return {
            "filename": filename,
            "content_type": content_type,
            "image_base64": base64.b64encode(data).decode("ascii"),
        }
