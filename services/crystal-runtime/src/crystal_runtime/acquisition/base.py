"""Image acquisition interfaces and shared OpenCV lifecycle support."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

import cv2

from crystal_runtime.contracts import ImageFrame
from crystal_runtime.exceptions import ImageAcquisitionError, VideoEndError


@runtime_checkable
class ImageSource(Protocol):
    """A source capable of acquiring one image frame."""

    def acquire(self) -> ImageFrame:
        """Acquire a single image frame."""
        ...


# A descriptive alias for callers that prefer the longer name.
ImageAcquisition = ImageSource


@runtime_checkable
class ManagedImageSource(ImageSource, Protocol):
    """An acquisition source with explicit lifecycle and reconnect operations."""

    def open(self) -> None:
        """Open the underlying capture resource."""
        ...

    def close(self) -> None:
        """Release the underlying capture resource."""
        ...

    def reconnect(self) -> None:
        """Reopen the source using bounded reconnect backoff."""
        ...


CaptureFactory = Callable[[Any], Any]
Sleep = Callable[[float], None]


class OpenCVSource:
    """Shared lifecycle for OpenCV file, USB, and network captures.

    ``max_reconnect_attempts`` is the total number of attempts made by
    :meth:`reconnect`, including the first attempt. Backoff is exponential and
    capped by ``max_backoff_seconds``. Capture factories and sleep functions are
    injectable so tests never require physical devices.
    """

    def __init__(
        self,
        source: Any,
        *,
        source_label: str | None = None,
        capture_factory: CaptureFactory | None = None,
        loop: bool = False,
        max_reconnect_attempts: int = 3,
        initial_backoff_seconds: float = 0.5,
        max_backoff_seconds: float = 5.0,
        sleep: Sleep | None = None,
    ) -> None:
        if max_reconnect_attempts < 0:
            raise ValueError("max_reconnect_attempts must be non-negative")
        if initial_backoff_seconds < 0 or max_backoff_seconds < 0:
            raise ValueError("reconnect backoff values must be non-negative")
        if max_backoff_seconds < initial_backoff_seconds:
            raise ValueError("max_backoff_seconds must be at least the initial backoff")
        self._source = source
        self._source_label = source_label or str(source)
        self._capture_factory = capture_factory or cv2.VideoCapture
        self._loop = loop
        self._max_reconnect_attempts = max_reconnect_attempts
        self._initial_backoff_seconds = initial_backoff_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._sleep = sleep or time.sleep
        self._capture: Any = None
        self._frame_number = 0
        self._stream_generation = 0
        self._reconnect_count = 0

    @property
    def reconnect_count(self) -> int:
        """Successful reopen operations, excluding the initial open."""
        return self._reconnect_count

    @property
    def stream_generation(self) -> int:
        """Incremented whenever a reconnect or video rewind starts a new stream."""
        return self._stream_generation

    @property
    def source(self) -> str:
        """Safe source metadata included in each acquired frame."""
        return self._source_label

    @property
    def is_open(self) -> bool:
        if self._capture is None:
            return False
        is_opened = getattr(self._capture, "isOpened", None)
        if not callable(is_opened):
            return True
        try:
            return bool(is_opened())
        except Exception:
            return False

    @property
    def capture(self) -> Any:
        """The current capture, primarily for lifecycle inspection."""
        return self._capture

    @property
    def frame_number(self) -> int:
        return self._frame_number

    @property
    def loop(self) -> bool:
        return self._loop

    def _validate_source(self) -> None:
        """Validate subclass-specific source metadata before opening."""

    def _create_capture(self) -> Any:
        return self._capture_factory(self._source)

    def _rewind(self) -> None:
        if self._capture is None:
            raise ImageAcquisitionError(f"Cannot rewind closed source: {self.source}")
        setter = getattr(self._capture, "set", None)
        if not callable(setter) or not setter(cv2.CAP_PROP_POS_FRAMES, 0):
            raise ImageAcquisitionError(f"Cannot rewind source: {self.source}")
        self._stream_generation += 1

    def _read_error(self, message: str) -> ImageAcquisitionError:
        return ImageAcquisitionError(message)

    def open(self) -> None:
        """Open the capture once, raising a classified acquisition error."""
        if self.is_open:
            return
        self.close()
        self._validate_source()
        capture = None
        try:
            capture = self._create_capture()
            if capture is None:
                raise ImageAcquisitionError(f"Could not open source: {self.source}")
            is_opened = getattr(capture, "isOpened", None)
            opened = bool(is_opened()) if callable(is_opened) else True
            if not opened:
                with contextlib.suppress(Exception):
                    capture.release()
                raise ImageAcquisitionError(f"Could not open source: {self.source}")
            self._capture = capture
        except ImageAcquisitionError:
            raise
        except Exception as exc:
            if capture is not None:
                with contextlib.suppress(Exception):
                    capture.release()
            raise ImageAcquisitionError(f"Could not open source: {self.source}") from exc

    def close(self) -> None:
        """Release the capture; repeated calls are safe."""
        capture, self._capture = self._capture, None
        if capture is not None:
            with contextlib.suppress(Exception):
                capture.release()

    # Lifecycle aliases for integrations that use connect/disconnect terminology.
    connect = open
    disconnect = close

    def reconnect(self) -> None:
        """Reopen with bounded exponential backoff and no unbounded retry loop."""
        self.close()
        attempts = max(1, self._max_reconnect_attempts)
        delay = self._initial_backoff_seconds
        last_error: ImageAcquisitionError | None = None
        for attempt in range(attempts):
            try:
                self.open()
                self._stream_generation += 1
                self._reconnect_count += 1
                return
            except ImageAcquisitionError as exc:
                last_error = exc
                if attempt + 1 < attempts and delay > 0:
                    self._sleep(delay)
                delay = min(self._max_backoff_seconds, delay * 2)
        if last_error is not None:
            raise last_error
        raise ImageAcquisitionError(f"Could not reconnect source: {self.source}")

    def _read_once(self) -> tuple[bool, Any]:
        if self._capture is None:
            return False, None
        try:
            return self._capture.read()
        except Exception:
            return False, None

    def acquire(self) -> ImageFrame:
        """Acquire one decoded frame and attach source/sequence metadata."""
        if not self.is_open:
            self.open()
        ok, image = self._read_once()
        if not ok and self._loop:
            self._rewind()
            ok, image = self._read_once()
        if not ok or image is None or getattr(image, "size", 0) == 0:
            raise self._read_error(f"Failed to acquire frame from source: {self.source}")
        self._frame_number += 1
        height, width = image.shape[:2]
        channels = 1 if image.ndim == 2 else image.shape[2]
        return ImageFrame(
            source=self.source,
            image=image,
            width=width,
            height=height,
            channels=channels,
            frame_number=self._frame_number,
        )

    def acquire_with_reconnect(self) -> ImageFrame:
        """Acquire once, reconnecting once after a transient read failure."""
        try:
            return self.acquire()
        except VideoEndError:
            # A finite video reaching EOF is a terminal source state, not a
            # transient capture failure. Reopening here silently loops MP4s.
            raise
        except ImageAcquisitionError:
            self.reconnect()
            return self.acquire()

    def __enter__(self) -> OpenCVSource:
        self.open()
        return self

    def __exit__(self, *_args) -> None:
        self.close()


__all__ = [
    "CaptureFactory",
    "ImageAcquisition",
    "ImageSource",
    "ManagedImageSource",
    "OpenCVSource",
]
