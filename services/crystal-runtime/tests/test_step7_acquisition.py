"""Step 7 acquisition adapter tests using recorded video and capture fakes."""

import importlib
from pathlib import Path

import cv2
import numpy as np
import pytest

from crystal_runtime.exceptions import ImageAcquisitionError, VideoEndError


def _load(module_name: str):
    spec = importlib.util.find_spec(module_name)
    assert spec is not None, f"Step 7 module is missing: {module_name}"
    return importlib.import_module(module_name)


class FakeCapture:
    def __init__(self, frames=None, *, opened: bool = True) -> None:
        self.frames = list(frames or [])
        self.opened = opened
        self.released = False

    def isOpened(self) -> bool:
        return self.opened and not self.released

    def read(self):
        if not self.frames:
            return False, None
        return True, self.frames.pop(0).copy()

    def release(self) -> None:
        self.released = True

    def set(self, _property, _value) -> bool:
        return True


def _frame(value: int = 100) -> np.ndarray:
    return np.full((2, 3, 3), value, dtype=np.uint8)


def test_video_source_reads_recorded_mp4_and_closes(tmp_path: Path) -> None:
    video = _load("crystal_runtime.acquisition.video")
    path = tmp_path / "recorded.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5.0, (64, 48))
    assert writer.isOpened(), "OpenCV MP4 writer is required for this synthetic test"
    writer.write(np.full((48, 64, 3), 40, dtype=np.uint8))
    writer.write(np.full((48, 64, 3), 180, dtype=np.uint8))
    writer.release()

    source = video.VideoSource(path)
    source.open()
    first = source.acquire()
    second = source.acquire()
    source.close()

    assert first.width == 64
    assert first.height == 48
    assert first.channels == 3
    assert second.frame_number == 2
    assert not source.is_open


def test_finite_video_end_does_not_reopen_as_reconnect(tmp_path: Path) -> None:
    video = _load("crystal_runtime.acquisition.video")
    path = tmp_path / "finite.mp4"
    path.write_bytes(b"video placeholder")
    captures = []

    def factory(_path):
        capture = FakeCapture([_frame()])
        captures.append(capture)
        return capture

    source = video.VideoSource(path, capture_factory=factory)
    source.acquire_with_reconnect()

    with pytest.raises(VideoEndError):
        source.acquire_with_reconnect()

    assert len(captures) == 1
    assert source.frame_number == 1
    source.close()


def test_looping_video_rewind_advances_stream_generation(tmp_path: Path) -> None:
    video = _load("crystal_runtime.acquisition.video")
    path = tmp_path / "loop.mp4"
    path.write_bytes(b"video placeholder")

    class RewindCapture(FakeCapture):
        def set(self, _property, _value) -> bool:
            self.frames = [_frame()]
            return True

    capture = RewindCapture([_frame()])
    source = video.VideoSource(path, loop=True, capture_factory=lambda _path: capture)

    source.acquire()
    assert source.stream_generation == 0
    source.acquire()

    assert source.stream_generation == 1
    assert source.frame_number == 2
    source.close()


def test_usb_reconnect_uses_bounded_backoff() -> None:
    usb = _load("crystal_runtime.acquisition.usb")
    captures = [
        FakeCapture(opened=False),
        FakeCapture(opened=False),
        FakeCapture([_frame()]),
    ]
    factory_sources = []
    sleeps = []

    def factory(device):
        factory_sources.append(device)
        return captures.pop(0)

    source = usb.USBCameraSource(
        3,
        capture_factory=factory,
        max_reconnect_attempts=2,
        initial_backoff_seconds=0.25,
        max_backoff_seconds=0.5,
        sleep=sleeps.append,
    )
    with pytest.raises(ImageAcquisitionError):
        source.open()
    source.reconnect()

    assert source.is_open
    assert source.reconnect_count == 1
    assert factory_sources == [3, 3, 3]
    assert sleeps == [0.25]
    assert source.acquire().source == "usb:3"
    source.close()


def test_usb_reconnect_exhaustion_is_bounded_and_releases_captures() -> None:
    usb = _load("crystal_runtime.acquisition.usb")
    pending = [FakeCapture(opened=False) for _ in range(2)]
    captures = list(pending)
    sleeps = []

    def factory(_device):
        return pending.pop(0)

    source = usb.USBCameraSource(
        0,
        capture_factory=factory,
        max_reconnect_attempts=2,
        initial_backoff_seconds=0.1,
        max_backoff_seconds=0.1,
        sleep=sleeps.append,
    )

    with pytest.raises(ImageAcquisitionError, match="Could not open source"):
        source.reconnect()

    assert pending == []
    assert all(capture.released for capture in captures)
    assert sleeps == [0.1]
    assert not source.is_open


def test_rtsp_source_validates_url_and_acquires_frames() -> None:
    rtsp = _load("crystal_runtime.acquisition.rtsp")
    capture = FakeCapture([_frame(90)])
    source = rtsp.RTSPCameraSource("rtsp://camera.test/live", capture_factory=lambda _url: capture)

    frame = source.acquire()

    assert frame.source == "rtsp://camera.test/live"
    assert frame.frame_number == 1
    assert capture.released is False
    source.close()
    assert capture.released
    with pytest.raises(ImageAcquisitionError):
        rtsp.RTSPCameraSource("https://camera.test/live").open()


def test_open_releases_capture_when_status_check_fails() -> None:
    usb = _load("crystal_runtime.acquisition.usb")

    class BrokenCapture(FakeCapture):
        def isOpened(self) -> bool:
            raise RuntimeError("capture status failed")

    capture = BrokenCapture()
    source = usb.USBCameraSource(0, capture_factory=lambda _device: capture)
    with pytest.raises(ImageAcquisitionError):
        source.open()

    assert capture.released
