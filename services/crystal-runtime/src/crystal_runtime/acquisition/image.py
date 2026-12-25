"""Local filesystem image acquisition adapter."""

from pathlib import Path

import cv2

from crystal_runtime.acquisition.base import ImageSource
from crystal_runtime.contracts import ImageFrame
from crystal_runtime.exceptions import ImageAcquisitionError


class LocalImageSource:
    """Acquire and decode a local image using OpenCV."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def acquire(self) -> ImageFrame:
        if not self._path.exists():
            raise ImageAcquisitionError(f"Image file does not exist: {self._path}")
        if not self._path.is_file():
            raise ImageAcquisitionError(f"Image path is not a file: {self._path}")

        image = cv2.imread(str(self._path), cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            raise ImageAcquisitionError(f"Failed to decode image file: {self._path}")

        height, width = image.shape[:2]
        channels = 1 if image.ndim == 2 else image.shape[2]
        return ImageFrame(
            source=str(self._path),
            image=image,
            width=width,
            height=height,
            channels=channels,
        )


# Backwards-compatible descriptive names.
LocalImageAcquisition = LocalImageSource
LocalImageAdapter = LocalImageSource

__all__ = ["ImageSource", "LocalImageAcquisition", "LocalImageAdapter", "LocalImageSource"]
