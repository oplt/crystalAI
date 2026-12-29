"""Camera failures must remain observable after a runtime exits."""

import io
import struct
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

import crystal_runtime.cli as cli
from crystal_runtime.cli import build_parser, main
from crystal_runtime.communication.event_publisher import EventPublisher
from crystal_runtime.communication.heartbeat import HeartbeatSender
from crystal_runtime.config import RuntimeConfig
from crystal_runtime.contracts import ImageFrame
from crystal_runtime.pipeline.continuous import ContinuousPipeline


def test_failed_recipe_startup_publishes_error_health_on_close():
    sent = []

    def fail_recipe():
        raise ValueError("No active deployment")

    pipeline = ContinuousPipeline(
        RuntimeConfig(),
        source=SimpleNamespace(),
        pipeline=SimpleNamespace(),
        recipe_synchronizer=SimpleNamespace(sync_once=fail_recipe, stop=lambda **_: None),
    )
    pipeline.heartbeat = HeartbeatSender(
        SimpleNamespace(heartbeat=sent.append), pipeline.snapshot_health
    )
    with pytest.raises(ValueError, match="No active deployment"):
        pipeline.start()
    pipeline.close()

    assert len(sent) == 1
    assert sent[0].status == "error"
    assert sent[0].metrics.last_error == "No active deployment"


def test_finished_capture_publishes_stopped_health_on_close():
    sent = []

    def exhausted():
        raise StopIteration

    pipeline = ContinuousPipeline(
        RuntimeConfig(), source=SimpleNamespace(acquire=exhausted), pipeline=SimpleNamespace()
    )
    pipeline.heartbeat = HeartbeatSender(
        SimpleNamespace(heartbeat=sent.append), pipeline.snapshot_health
    )
    pipeline.start()
    assert pipeline.wait(2)
    pipeline.close()

    assert sent[-1].status == "stopped"


def test_cli_exits_with_error_for_missing_video(tmp_path, capsys):
    assert (
        main(
            ["--continuous", "--video", str(tmp_path / "missing.mp4"), "--reconnect-attempts", "0"]
        )
        == 1
    )
    assert "Video file does not exist" in capsys.readouterr().err


@pytest.mark.parametrize("value,expected", [("0", 0), ("2", 2), ("/dev/video0", "/dev/video0")])
def test_usb_cli_accepts_indices_and_device_paths(value, expected):
    assert build_parser().parse_args(["--usb", value]).usb == expected


def test_authenticated_continuous_mode_includes_required_preview(monkeypatch):
    seen = {}

    class FakePipeline:
        health = SimpleNamespace(engine_capabilities={})

        def __init__(self, *, config, event_publisher, **_kwargs):
            seen["preview_enabled"] = event_publisher.preview_enabled
            seen["camera_id"] = event_publisher.camera_id
            seen["config"] = config

        def start(self):
            pass

        def wait(self):
            pass

        def snapshot_health(self):
            return SimpleNamespace(status="stopped")

        def close(self):
            pass

    monkeypatch.setattr(cli, "ContinuousPipeline", FakePipeline)
    monkeypatch.setenv("CRYSTAL_RUNTIME_CAMERA_ID", "env-camera")
    monkeypatch.setenv("CRYSTAL_RUNTIME_API_TOKEN", "test-token")
    assert main(["--continuous", "--usb", "0"]) == 0
    assert seen["preview_enabled"] is True
    assert seen["camera_id"] == "env-camera"


def test_preview_compression_preserves_dimensions_within_size_limit():
    import base64

    image = np.random.default_rng(42).integers(0, 256, (256, 256, 3), dtype=np.uint8)
    frame = ImageFrame(source="test", image=image, width=256, height=256, channels=3)
    publisher = EventPublisher(SimpleNamespace(), preview_max_bytes=45_000)
    content = base64.b64decode(publisher.encode_preview(frame))

    assert len(content) <= 45_000
    decoded = cv2.imdecode(np.frombuffer(content, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape == image.shape


def test_preview_compression_keeps_the_size_limit_when_no_quality_fits():
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    frame = ImageFrame(source="test", image=image, width=8, height=8, channels=3)
    publisher = EventPublisher(SimpleNamespace(), preview_max_bytes=64)
    with pytest.raises(ValueError, match="size limit"):
        publisher.encode_preview(frame)


def test_preview_stream_emits_one_length_prefixed_jpeg_without_inference(tmp_path, monkeypatch):
    path = tmp_path / "preview.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5, (64, 48))
    assert writer.isOpened()
    writer.write(np.full((48, 64, 3), 80, dtype=np.uint8))
    writer.release()
    output = io.BytesIO()
    monkeypatch.setattr(cli.sys, "stdout", SimpleNamespace(buffer=output))
    monkeypatch.setattr(
        cli, "_create_provider", lambda *_: pytest.fail("preview created inference")
    )

    result = main(["--preview-stream", "--video", str(path), "--max-frames", "1"])

    payload = output.getvalue()
    size = struct.unpack("!I", payload[:4])[0]
    assert result == 0
    assert size <= 2 * 1024 * 1024
    assert size == len(payload) - 4
    assert payload[4:7] == b"\xff\xd8\xff"
    decoded = cv2.imdecode(np.frombuffer(payload[4:], dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape == (48, 64, 3)


def test_preview_stream_reports_capture_errors_and_closes_source(tmp_path, monkeypatch):
    output = io.BytesIO()
    monkeypatch.setattr(cli.sys, "stdout", SimpleNamespace(buffer=output))
    errors = io.StringIO()
    monkeypatch.setattr(cli.sys, "stderr", errors)
    result = main(
        [
            "--preview-stream",
            "--video",
            str(tmp_path / "missing.mp4"),
            "--reconnect-attempts",
            "0",
        ]
    )
    assert result == 1
    assert output.getvalue() == b""
    assert "Video file does not exist" in errors.getvalue()


def test_preview_stream_drops_old_frames_while_output_is_paced(monkeypatch):
    class FastSource:
        def __init__(self):
            self.count = 0
            self.closed = False

        def acquire(self):
            self.count += 1
            time.sleep(0.002)
            value = min(self.count, 255)
            return ImageFrame(
                source="test",
                image=np.full((16, 16, 3), value, dtype=np.uint8),
                width=16,
                height=16,
                channels=3,
            )

        def close(self):
            self.closed = True

    source = FastSource()
    output = io.BytesIO()
    monkeypatch.setattr(cli.sys, "stdout", SimpleNamespace(buffer=output))
    args = SimpleNamespace(max_frames=2)

    assert cli._preview_stream_main(args, source) == 0

    payload = output.getvalue()
    frames = []
    offset = 0
    while offset < len(payload):
        size = struct.unpack("!I", payload[offset : offset + 4])[0]
        offset += 4
        encoded = np.frombuffer(payload[offset : offset + size], dtype=np.uint8)
        frames.append(cv2.imdecode(encoded, cv2.IMREAD_COLOR))
        offset += size
    assert len(frames) == 2
    assert frames[1].mean() > frames[0].mean() + 30
    assert source.count > 40
    assert source.closed
