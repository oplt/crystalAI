"""Real frame transport across simulator publication and runtime acquisition."""

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import cv2
import numpy as np
import pytest

from crystal_runtime.acquisition.replay import ReplayAcquisition
from crystal_runtime.industrial.contracts import IndustrialTriggerMessage


def fixture(tmp_path):
    identity = str(uuid4())
    ok, encoded = cv2.imencode(".png", np.full((4, 4, 3), 127, dtype=np.uint8))
    assert ok
    content = encoded.tobytes()
    (tmp_path / f"{identity}.frame").write_bytes(content)
    (tmp_path / f"{identity}.json").write_text(
        json.dumps(
            {
                "sequence_id": identity,
                "product_id": "part",
                "filename": "frame.png",
                "content_type": "image/png",
                "frame_sha256": hashlib.sha256(content).hexdigest(),
            }
        )
    )
    now = datetime.now(UTC)
    trigger = IndustrialTriggerMessage(
        sequence_id=identity,
        product_id="part",
        issued_at=now,
        expires_at=now + timedelta(seconds=30),
    )
    return content, trigger


def test_exact_uploaded_bytes(tmp_path):
    content, trigger = fixture(tmp_path)
    payload = ReplayAcquisition(tmp_path).capture(trigger)
    assert base64.b64decode(payload["image_base64"]) == content


@pytest.mark.parametrize("problem", ["checksum", "missing", "symlink", "product", "oversized"])
def test_replay_never_falls_back_to_latest_camera_frame(tmp_path, problem):
    _, trigger = fixture(tmp_path)
    path = tmp_path / f"{trigger.sequence_id}.frame"
    if problem == "checksum":
        path.write_bytes(b"corrupt")
    elif problem == "missing":
        path.unlink()
    elif problem == "symlink":
        other = tmp_path / "other"
        path.rename(other)
        path.symlink_to(other)
    elif problem == "product":
        trigger.product_id = "wrong"
    with pytest.raises((ValueError, FileNotFoundError)):
        ReplayAcquisition(tmp_path, max_bytes=1 if problem == "oversized" else 8192).capture(
            trigger
        )
