"""Bounded subprocess adapter for recipe-free camera preview streams."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shlex
import signal
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from backend.core.config import settings
from backend.core.db.session import SessionLocal
from backend.modules.crystal.cameras.models import CameraStatus, CrystalCamera
from backend.modules.crystal.cameras.schemas import MAX_PREVIEW_BYTES
from backend.modules.crystal.cameras.service import CameraService, _camera_source_config

MAX_LIVE_PREVIEW_BYTES = MAX_PREVIEW_BYTES
_FRAME_READ_TIMEOUT_SECONDS = 20.0
_STARTUP_TIMEOUT_SECONDS = 30.0
_STOP_TIMEOUT_SECONDS = 2.0
_SLOT_WAIT_SECONDS = 0.25
_STDERR_RETAIN_BYTES = 8192
_JPEG_HEADER_BYTES = 4
_PREVIEW_SLOTS = asyncio.Semaphore(4)
logger = logging.getLogger(__name__)


def preview_command(camera: CrystalCamera) -> list[str]:
    """Build a validated standalone runtime preview command without shell parsing."""
    if camera.status == CameraStatus.INACTIVE.value:
        raise HTTPException(status_code=409, detail="Camera is inactive.")
    kind = camera.source_type
    config = _camera_source_config(kind, camera.source_config_json)
    try:
        command = shlex.split(settings.CRYSTAL_RUNTIME_COMMAND)
    except ValueError as exc:
        raise HTTPException(
            status_code=503, detail="Camera preview runtime is misconfigured."
        ) from exc
    if not command:
        raise HTTPException(status_code=503, detail="Camera preview runtime is not configured.")
    args = [*command, "--preview-stream"]
    if kind == "mp4":
        args.extend(["--video", str(config["path"]), "--loop-video"])
    elif kind == "usb":
        args.extend(["--usb", str(config.get("device", config.get("device_index", 0)))])
    elif kind == "rtsp":
        args.extend(["--rtsp", config["url"]])
        args.extend(["--rtsp-allowed-endpoint", config["url"]])
        for network in settings.CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS:
            args.extend(["--rtsp-allowed-ip", network])
        args.extend(["--rtsp-egress-policy", settings.CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY])
    else:
        raise HTTPException(status_code=422, detail="Camera source type is unsupported.")
    return args


async def open_camera_preview(
    service: CameraService, user_id: str, camera_id: str
) -> PreviewRuntime:
    """Authorize and open the saved camera source, then release the DB session."""
    camera = await service.get_camera(user_id=user_id, camera_id=camera_id)
    command = preview_command(camera)
    await service.db.rollback()
    return await PreviewRuntime.start(command)


class PreviewRuntime:
    """Own one runtime subprocess and its bounded length-prefixed JPEG stream."""

    def __init__(self, process: Any) -> None:
        self.process = process
        self._stderr = bytearray()
        self._stderr_task = asyncio.create_task(self._drain_stderr())
        self.frame_number = 0
        self.first_frame: bytes | None = None
        self.session_id = str(uuid4())
        self._slot_acquired = True

    @classmethod
    async def start(cls, command: list[str]) -> PreviewRuntime:
        try:
            await asyncio.wait_for(_PREVIEW_SLOTS.acquire(), timeout=_SLOT_WAIT_SECONDS)
        except TimeoutError as exc:
            raise HTTPException(status_code=503, detail="Camera preview capacity is full.") from exc
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except HTTPException:
            _PREVIEW_SLOTS.release()
            raise
        except (OSError, ValueError) as exc:
            _PREVIEW_SLOTS.release()
            raise HTTPException(
                status_code=503, detail="Could not start camera preview runtime."
            ) from exc
        except BaseException:
            _PREVIEW_SLOTS.release()
            raise
        runtime = cls(process)
        try:
            runtime.first_frame = await asyncio.wait_for(
                runtime.read_frame(), timeout=_STARTUP_TIMEOUT_SECONDS
            )
        except TimeoutError as exc:
            await runtime.close()
            raise HTTPException(
                status_code=503, detail="Camera preview runtime timed out."
            ) from exc
        except (ValueError, asyncio.IncompleteReadError, OSError) as exc:
            detail = re.sub(r"(?<=://)[^/\s@]+@", "***@", runtime.safe_error())
            await runtime.close()
            raise HTTPException(status_code=503, detail=detail) from exc
        except BaseException:
            await asyncio.shield(runtime.close())
            raise
        return runtime

    async def _drain_stderr(self) -> None:
        stream = self.process.stderr
        if stream is None:
            return
        while chunk := await stream.read(1024):
            self._stderr.extend(chunk)
            if len(self._stderr) > _STDERR_RETAIN_BYTES:
                del self._stderr[:-_STDERR_RETAIN_BYTES]

    def safe_error(self) -> str:
        text = bytes(self._stderr).decode("utf-8", errors="replace")
        for line in reversed(text.splitlines()):
            if line.startswith("Error:"):
                return line[:300]
        return "Camera preview runtime could not acquire a frame."

    async def read_frame(self) -> bytes:
        stdout = self.process.stdout
        if stdout is None:
            raise ValueError("Camera preview runtime has no output stream.")
        header = await asyncio.wait_for(
            stdout.readexactly(_JPEG_HEADER_BYTES), timeout=_FRAME_READ_TIMEOUT_SECONDS
        )
        length = int.from_bytes(header, "big")
        if length < _JPEG_HEADER_BYTES or length > MAX_LIVE_PREVIEW_BYTES:
            raise ValueError("Camera preview frame exceeds the size limit.")
        frame = await asyncio.wait_for(
            stdout.readexactly(length), timeout=_FRAME_READ_TIMEOUT_SECONDS
        )
        if not frame.startswith(b"\xff\xd8\xff") or not frame.endswith(b"\xff\xd9"):
            raise ValueError("Camera preview runtime returned invalid JPEG data.")
        self.frame_number += 1
        return frame

    async def frames(self, first: bytes) -> AsyncIterator[bytes]:
        yield first
        while self.process.returncode is None:
            try:
                yield await self.read_frame()
            except (TimeoutError, asyncio.IncompleteReadError, OSError):
                return
            except ValueError:
                return

    async def close(self) -> None:
        # A terminated CLI may still have an FFmpeg child in its session.
        self._signal_process_group(signal.SIGTERM)
        if self.process.returncode is None:
            try:
                await asyncio.wait_for(self.process.wait(), timeout=_STOP_TIMEOUT_SECONDS)
            except TimeoutError:
                self._signal_process_group(signal.SIGKILL)
                await self.process.wait()
        if not self._stderr_task.done():
            self._stderr_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._stderr_task
        if self._slot_acquired:
            self._slot_acquired = False
            _PREVIEW_SLOTS.release()

    def _signal_process_group(self, value: signal.Signals) -> None:
        pid = getattr(self.process, "pid", None)
        if pid is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(pid, value)
            return
        method = self.process.terminate if value == signal.SIGTERM else self.process.kill
        method()


async def stream_camera_preview(
    runtime: PreviewRuntime, camera_id: str, user_id: str
) -> AsyncIterator[bytes]:
    """Stream frames and sample them into the existing camera preview/health state."""
    first = runtime.first_frame
    if first is None:
        await runtime.close()
        return

    # Keep draining stdout even while the HTTP client or preview persistence is slow.
    # Each consumer only needs the newest frame, so neither queue can grow without bound.
    frames: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=1)
    samples: asyncio.Queue[tuple[bytes, int] | None] = asyncio.Queue(maxsize=1)
    stop_reader = asyncio.Event()
    _replace_latest(samples, (first, runtime.frame_number))
    sampler_task = asyncio.create_task(
        _sample_preview_frames(samples, frames, stop_reader, runtime, camera_id, user_id)
    )
    reader_task = asyncio.create_task(_read_preview_frames(frames, samples, stop_reader, runtime))
    try:
        yield len(first).to_bytes(4, "big") + first
        while True:
            if frames.empty() and reader_task.done():
                break
            frame = await frames.get()
            if frame is None:
                break
            yield len(frame).to_bytes(4, "big") + frame
        if sampler_task.done() and (sampling_error := await sampler_task):
            raise sampling_error
    finally:
        stop_reader.set()
        for task in (reader_task, sampler_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(reader_task, sampler_task, return_exceptions=True)
        await _stop_live_preview(runtime, camera_id, user_id)


async def _stop_live_preview(runtime: PreviewRuntime, camera_id: str, user_id: str) -> None:
    async def cleanup() -> None:
        try:
            async with SessionLocal() as preview_db:
                service = CameraService(preview_db)
                await service.stop_live_preview(
                    camera_id, user_id=user_id, session_id=runtime.session_id
                )
        except Exception as exc:
            logger.warning(
                "Camera preview health cleanup failed camera_id=%s error_type=%s",
                camera_id,
                type(exc).__name__,
            )
        finally:
            await runtime.close()

    cleanup_task = asyncio.create_task(cleanup())
    try:
        await asyncio.shield(cleanup_task)
    except asyncio.CancelledError:
        await cleanup_task
        raise


def _replace_latest[Item](queue: asyncio.Queue[Item], item: Item) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    queue.put_nowait(item)


async def _sample_preview_frames(
    samples: asyncio.Queue[tuple[bytes, int] | None],
    frames: asyncio.Queue[bytes | None],
    stop_reader: asyncio.Event,
    runtime: PreviewRuntime,
    camera_id: str,
    user_id: str,
) -> Exception | None:
    try:
        while (sample := await samples.get()) is not None:
            frame, frame_number = sample
            async with SessionLocal() as preview_db:
                service = CameraService(preview_db)
                active = await service.store_live_preview(
                    camera_id,
                    frame,
                    frame_number,
                    user_id=user_id,
                    session_id=runtime.session_id,
                )
            if not active:
                stop_reader.set()
                _replace_latest(frames, None)
                return None
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        stop_reader.set()
        _replace_latest(frames, None)
        return exc
    return None


async def _read_preview_frames(
    frames: asyncio.Queue[bytes | None],
    samples: asyncio.Queue[tuple[bytes, int] | None],
    stop_reader: asyncio.Event,
    runtime: PreviewRuntime,
) -> None:
    try:
        while not stop_reader.is_set() and runtime.process.returncode is None:
            try:
                frame = await runtime.read_frame()
            except (TimeoutError, asyncio.IncompleteReadError, OSError, ValueError):
                return
            _replace_latest(frames, frame)
            if runtime.frame_number % 25 == 0:
                _replace_latest(samples, (frame, runtime.frame_number))
    finally:
        if not frames.full():
            frames.put_nowait(None)
