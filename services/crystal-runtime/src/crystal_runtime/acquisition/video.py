"""Recorded MP4/video acquisition with optional looping."""

from pathlib import Path

import cv2

from crystal_runtime.acquisition.base import OpenCVSource
from crystal_runtime.exceptions import ImageAcquisitionError, VideoEndError


class VideoSource(OpenCVSource):
    """Read frames from a recorded video file using OpenCV."""

    def __init__(self, path: str | Path, *, loop: bool = False, **kwargs) -> None:
        self._path = Path(path)
        super().__init__(str(self._path), source_label=str(self._path), loop=loop, **kwargs)

    @property
    def path(self) -> Path:
        return self._path

    def _validate_source(self) -> None:
        if not self._path.exists():
            raise ImageAcquisitionError(f"Video file does not exist: {self._path}")
        if not self._path.is_file():
            raise ImageAcquisitionError(f"Video path is not a file: {self._path}")

    def _rewind(self) -> None:
        if self._capture is None:
            raise VideoEndError(f"Cannot rewind closed video: {self._path}")
        setter = getattr(self._capture, "set", None)
        if not callable(setter) or not setter(cv2.CAP_PROP_POS_FRAMES, 0):
            raise VideoEndError(f"Cannot rewind video: {self._path}")
        self._stream_generation += 1

    def _read_error(self, message: str) -> ImageAcquisitionError:
        if not self.loop:
            return VideoEndError(message)
        return ImageAcquisitionError(message)


# Descriptive compatibility names for callers using adapter terminology.
VideoAcquisition = VideoSource
LocalVideoSource = VideoSource
RecordedVideoSource = VideoSource
MP4VideoSource = VideoSource

__all__ = [
    "LocalVideoSource",
    "MP4VideoSource",
    "RecordedVideoSource",
    "VideoAcquisition",
    "VideoSource",
    "VideoEndError",
]
