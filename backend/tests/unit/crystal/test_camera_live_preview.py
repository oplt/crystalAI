"""Recipe-free live preview remains bounded and uses the configured runtime."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.crystal.cameras import live_preview
from backend.modules.crystal.cameras import service as camera_service
from backend.modules.crystal.cameras.service import CameraService
from fastapi import HTTPException


def camera(**overrides):
    values = {
        "id": "camera-1",
        "status": "offline",
        "source_type": "rtsp",
        "source_config_json": {"url": "rtsp://192.168.0.216:8554/"},
        "health_json": {},
        "last_heartbeat_at": None,
        "preview_updated_at": None,
    }
    return SimpleNamespace(**(values | overrides))


def test_preview_command_uses_saved_rtsp_source_and_exact_operator_policy(monkeypatch):
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_COMMAND", "/opt/runtime/bin/crystal-runtime")
    monkeypatch.setattr(
        settings, "CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS", ["rtsp://192.168.0.216:8554/"]
    )
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS", ["192.168.0.216/32"])
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY", "CAMERA_NETWORK_ONLY")

    command = live_preview.preview_command(camera())

    assert command == [
        "/opt/runtime/bin/crystal-runtime",
        "--preview-stream",
        "--rtsp",
        "rtsp://192.168.0.216:8554/",
        "--rtsp-allowed-endpoint",
        "rtsp://192.168.0.216:8554/",
        "--rtsp-allowed-ip",
        "192.168.0.216/32",
        "--rtsp-egress-policy",
        "CAMERA_NETWORK_ONLY",
    ]


@pytest.mark.parametrize(
    "camera_value,code",
    [
        (camera(status="inactive"), 409),
        (camera(source_config_json={"url": "rtsp://8.8.8.8/"}), 422),
    ],
)
def test_preview_command_rejects_inactive_or_unconfined_source(camera_value, code, monkeypatch):
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS", [])
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS", [])
    monkeypatch.setattr(settings, "CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY", "")
    with pytest.raises(HTTPException) as error:
        live_preview.preview_command(camera_value)
    assert error.value.status_code == code


@pytest.mark.asyncio
async def test_health_marks_preview_only_when_it_matches_latest_result():
    acquired_at = datetime(2026, 12, 29, 12, tzinfo=UTC)
    entity = camera(status="active", preview_updated_at=acquired_at)
    repo = AsyncMock()
    repo.get_latest_event.return_value = SimpleNamespace(
        acquired_at=acquired_at,
        frame_number=7,
        result_json={"model_id": "m1", "model_version": "1", "width": 10, "height": 10},
    )
    service = CameraService(AsyncMock(), repo=repo)

    matching = await service.get_health(entity)
    assert matching.preview_matches_result is True

    entity.preview_updated_at = datetime(2026, 12, 29, 12, 0, 1, tzinfo=UTC)
    mismatch = await service.get_health(entity)
    assert mismatch.preview_matches_result is False


class FakeProcess:
    def __init__(self, data: bytes) -> None:
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        self.stdout.feed_data(data)
        self.returncode = None
        self.pid = 1234

    def terminate(self):
        self.returncode = 0
        self.stdout.feed_eof()
        self.stderr.feed_eof()

    def kill(self):
        self.terminate()

    async def wait(self):
        return self.returncode


@pytest.mark.asyncio
async def test_runtime_accepts_only_bounded_complete_jpeg_frames():
    jpeg = b"\xff\xd8\xffimage\xff\xd9"
    process = FakeProcess(len(jpeg).to_bytes(4, "big") + jpeg)
    runtime = live_preview.PreviewRuntime(process)
    runtime._slot_acquired = False
    assert await runtime.read_frame() == jpeg
    assert runtime.frame_number == 1
    await runtime.close()


@pytest.mark.asyncio
async def test_runtime_starts_an_isolated_process_group_and_closes_it(monkeypatch):
    jpeg = b"\xff\xd8\xffimage\xff\xd9"
    process = FakeProcess(len(jpeg).to_bytes(4, "big") + jpeg)
    options = {}

    async def spawn(*_command, **kwargs):
        options.update(kwargs)
        return process

    signals = []

    def kill_group(pid, value):
        signals.append((pid, value))
        process.terminate()

    monkeypatch.setattr(live_preview.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(live_preview.os, "killpg", kill_group)
    runtime = await live_preview.PreviewRuntime.start(["runtime", "--preview-stream"])

    assert runtime.first_frame == jpeg
    assert options["start_new_session"] is True
    await runtime.close()
    assert signals == [(process.pid, live_preview.signal.SIGTERM)]


@pytest.mark.asyncio
async def test_startup_timeout_reaps_process_group_and_releases_capacity(monkeypatch):
    process = FakeProcess(b"")
    monkeypatch.setattr(live_preview, "_STARTUP_TIMEOUT_SECONDS", 0.01)

    async def spawn(*_command, **_kwargs):
        return process

    signals = []

    def kill_group(pid, value):
        signals.append((pid, value))
        process.terminate()

    monkeypatch.setattr(live_preview.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(live_preview.os, "killpg", kill_group)
    with pytest.raises(HTTPException) as error:
        await live_preview.PreviewRuntime.start(["runtime", "--preview-stream"])

    assert error.value.status_code == 503
    assert process.returncode == 0
    assert signals == [(process.pid, live_preview.signal.SIGTERM)]
    assert not live_preview._PREVIEW_SLOTS.locked()


@pytest.mark.asyncio
async def test_cancelled_startup_reaps_process_group(monkeypatch):
    process = FakeProcess(b"")
    spawned = asyncio.Event()

    async def spawn(*_command, **_kwargs):
        spawned.set()
        return process

    signals = []

    def kill_group(pid, value):
        signals.append((pid, value))
        process.terminate()

    monkeypatch.setattr(live_preview.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(live_preview.os, "killpg", kill_group)
    task = asyncio.create_task(live_preview.PreviewRuntime.start(["runtime", "--preview-stream"]))
    await spawned.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert process.returncode == 0
    assert signals == [(process.pid, live_preview.signal.SIGTERM)]
    assert not live_preview._PREVIEW_SLOTS.locked()

    oversized = FakeProcess((live_preview.MAX_LIVE_PREVIEW_BYTES + 1).to_bytes(4, "big"))
    runtime = live_preview.PreviewRuntime(oversized)
    runtime._slot_acquired = False
    with pytest.raises(ValueError, match="size limit"):
        await runtime.read_frame()
    await runtime.close()


@pytest.mark.asyncio
async def test_live_preview_drops_stale_frames_while_storage_and_consumer_are_slow(monkeypatch):
    def jpeg(number):
        return b"\xff\xd8\xff" + number.to_bytes(4, "big") + b"\xff\xd9"

    storage_entered = asyncio.Event()
    frame_limit_reached = asyncio.Event()
    release_storage = asyncio.Event()
    read_count = 1

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Service:
        async def store_live_preview(self, *_args, **_kwargs):
            storage_entered.set()
            await release_storage.wait()
            return True

        async def stop_live_preview(self, *_args, **_kwargs):
            return None

    class Runtime:
        first_frame = jpeg(1)
        frame_number = 1
        session_id = "preview-1"
        process = SimpleNamespace(returncode=None)
        closed = False

        async def read_frame(self):
            nonlocal read_count
            await asyncio.sleep(0)
            read_count += 1
            self.frame_number += 1
            if read_count >= 40:
                frame_limit_reached.set()
            return jpeg(read_count)

        async def close(self):
            self.closed = True
            self.process.returncode = 0

    monkeypatch.setattr(live_preview, "SessionLocal", Session)
    monkeypatch.setattr(live_preview, "CameraService", lambda _db: Service())
    runtime = Runtime()
    stream = live_preview.stream_camera_preview(runtime, "camera-1", "user-1")
    try:
        first_packet = await asyncio.wait_for(anext(stream), timeout=0.5)
        assert int.from_bytes(first_packet[:4], "big") == len(jpeg(1))
        assert first_packet[4:] == jpeg(1)
        await asyncio.wait_for(storage_entered.wait(), timeout=0.5)
        await asyncio.wait_for(frame_limit_reached.wait(), timeout=0.5)

        # The consumer has been paused while frames keep arriving and persistence blocks.
        latest_packet = await asyncio.wait_for(anext(stream), timeout=0.5)
        assert int.from_bytes(latest_packet[:4], "big") == len(latest_packet) - 4
        assert int.from_bytes(latest_packet[7:-2], "big") >= 40
    finally:
        release_storage.set()
        await stream.aclose()
    assert runtime.closed is True


@pytest.mark.asyncio
async def test_sampled_live_preview_preserves_fresh_runtime_metrics(monkeypatch):
    now = datetime.now(UTC)
    existing_metrics = {"status": "running", "frames_acquired": 88, "frames_inferred": 81}
    entity = camera(
        status="active",
        last_heartbeat_at=now,
        health_json=existing_metrics.copy(),
        preview_storage_key=None,
    )
    db = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = entity
    storage = SimpleNamespace(put_bytes=AsyncMock())
    service = CameraService(db, repo=repo, storage=storage)
    service._discard_unreferenced_preview = AsyncMock()
    monkeypatch.setattr(camera_service, "authorize_crystal_operator", AsyncMock())
    content = b"\xff\xd8\xffsnapshot\xff\xd9"

    assert await service.store_live_preview(
        "camera-1", content, 4, user_id="user-1", session_id="preview-1"
    )

    storage.put_bytes.assert_awaited_once()
    db.commit.assert_awaited_once()
    assert entity.preview_storage_key.startswith("crystal/camera-previews/camera-1/")
    assert entity.health_json == existing_metrics
    assert entity.last_heartbeat_at == now


@pytest.mark.asyncio
async def test_live_preview_owns_and_stops_its_health_session(monkeypatch):
    entity = camera(
        status="offline", last_heartbeat_at=None, health_json={}, preview_storage_key=None
    )
    db = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = entity
    storage = SimpleNamespace(put_bytes=AsyncMock())
    service = CameraService(db, repo=repo, storage=storage)
    service._discard_unreferenced_preview = AsyncMock()
    monkeypatch.setattr(camera_service, "authorize_crystal_operator", AsyncMock())
    jpeg = b"\xff\xd8\xffsnapshot\xff\xd9"

    await service.store_live_preview("camera-1", jpeg, 1, user_id="user-1", session_id="preview-1")
    first_started = entity.health_json["preview_started_at"]
    await service.store_live_preview("camera-1", jpeg, 26, user_id="user-1", session_id="preview-1")

    assert entity.health_json["provider"] == "preview"
    assert entity.health_json["preview_session_id"] == "preview-1"
    assert entity.health_json["preview_started_at"] == first_started
    assert entity.health_json["frames_acquired"] == 26
    await service.stop_live_preview("camera-1", user_id="user-1", session_id="preview-old")
    assert entity.status == "active"
    await service.stop_live_preview("camera-1", user_id="user-1", session_id="preview-1")
    assert entity.status == "offline"
    assert entity.health_json["status"] == "stopped"


@pytest.mark.asyncio
@pytest.mark.parametrize("stop_before_reconnect", [True, False])
async def test_reconnected_preview_immediately_takes_over_health(
    monkeypatch, stop_before_reconnect
):
    entity = camera(preview_storage_key=None)
    db = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = entity
    repo.get_latest_event.return_value = None
    service = CameraService(db, repo=repo, storage=SimpleNamespace(put_bytes=AsyncMock()))
    service._discard_unreferenced_preview = AsyncMock()
    monkeypatch.setattr(camera_service, "authorize_crystal_operator", AsyncMock())
    jpeg = b"\xff\xd8\xffsnapshot\xff\xd9"

    await service.store_live_preview("camera-1", jpeg, 1, user_id="user-1", session_id="old")
    if stop_before_reconnect:
        await service.stop_live_preview("camera-1", user_id="user-1", session_id="old")
        assert entity.status == "offline"

    await service.store_live_preview("camera-1", jpeg, 1, user_id="user-1", session_id="new")
    assert entity.status == "active"
    assert entity.health_json["status"] == "running"
    assert entity.health_json["preview_session_id"] == "new"

    # A previous connection finishing late must not steal or stop the new health.
    await service.store_live_preview("camera-1", jpeg, 26, user_id="user-1", session_id="old")
    await service.stop_live_preview("camera-1", user_id="user-1", session_id="old")
    assert entity.status == "active"
    assert entity.health_json["preview_session_id"] == "new"

    await service.store_live_preview("camera-1", jpeg, 26, user_id="user-1", session_id="new")
    health = await service.get_health(entity)
    assert health.status == "active"
    assert health.stale is False
