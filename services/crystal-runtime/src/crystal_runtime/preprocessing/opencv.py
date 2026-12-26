"""OpenCV image validation and preprocessing."""

import cv2
import numpy as np

from crystal_runtime.config import ModelMetadata, ResizeStrategy
from crystal_runtime.contracts import ImageFrame, PreprocessedTensor, PreprocessMetadata
from crystal_runtime.exceptions import ImageValidationError


def validate_image(frame: ImageFrame) -> None:
    """Validate image shape, numeric data, and source metadata."""
    image = frame.image
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise ImageValidationError("Image array is empty.")
    if image.ndim not in (2, 3):
        raise ImageValidationError(f"Unsupported image dimensions: {image.ndim}D.")
    if image.ndim == 3 and image.shape[2] not in (1, 3, 4):
        raise ImageValidationError(f"Unsupported channel count: {image.shape[2]}.")
    if not np.issubdtype(image.dtype, np.number):
        raise ImageValidationError(f"Unsupported image dtype: {image.dtype}.")
    if not np.isfinite(image).all():
        raise ImageValidationError("Image contains non-finite pixel values.")
    if frame.width <= 0 or frame.height <= 0:
        raise ImageValidationError(f"Invalid image dimensions: {frame.width}x{frame.height}.")

    image_height, image_width = image.shape[:2]
    if frame.width != image_width or frame.height != image_height:
        raise ImageValidationError(
            f"Image metadata dimensions ({frame.width}x{frame.height}) "
            f"disagree with array shape ({image_width}x{image_height})."
        )
    actual_channels = 1 if image.ndim == 2 else image.shape[2]
    if frame.channels != actual_channels:
        raise ImageValidationError(
            f"Image metadata channels ({frame.channels}) disagree with array channels "
            f"({actual_channels})."
        )


def _to_rgb(image: np.ndarray) -> np.ndarray:
    """Convert BGR, BGRA, or grayscale image to a three-channel RGB array."""
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
    if image.shape[2] == 1:
        return cv2.cvtColor(image[:, :, 0], cv2.COLOR_GRAY2RGB)
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def _center_crop(
    image: np.ndarray, target_width: int, target_height: int
) -> tuple[np.ndarray, int, int, int, int]:
    """Center-crop to the target aspect ratio and return its source geometry."""
    height, width = image.shape[:2]
    target_aspect = target_width / target_height
    if width / height > target_aspect:
        crop_height = height
        crop_width = min(width, max(1, round(height * target_aspect)))
    else:
        crop_width = width
        crop_height = min(height, max(1, round(width / target_aspect)))

    left = (width - crop_width) // 2
    top = (height - crop_height) // 2
    cropped = image[top : top + crop_height, left : left + crop_width]
    return cropped, left, top, crop_width, crop_height


def preprocess_image(frame: ImageFrame, metadata: ModelMetadata) -> PreprocessedTensor:
    """Validate, crop or resize, normalize, and convert a frame to NCHW float32."""
    validate_image(frame)
    rgb = _to_rgb(frame.image)
    original_height, original_width = rgb.shape[:2]
    target_width = metadata.input_width
    target_height = metadata.input_height
    crop_x = 0
    crop_y = 0
    crop_width = original_width
    crop_height = original_height
    if metadata.resize_strategy == ResizeStrategy.CROP:
        rgb, crop_x, crop_y, crop_width, crop_height = _center_crop(
            rgb, target_width, target_height
        )

    if metadata.resize_strategy == ResizeStrategy.LETTERBOX:
        scale = min(target_width / original_width, target_height / original_height)
        resized_width = min(target_width, max(1, round(original_width * scale)))
        resized_height = min(target_height, max(1, round(original_height * scale)))
        resized = cv2.resize(rgb, (resized_width, resized_height), interpolation=cv2.INTER_LINEAR)

        horizontal_padding = target_width - resized_width
        vertical_padding = target_height - resized_height
        left = horizontal_padding // 2
        right = horizontal_padding - left
        top = vertical_padding // 2
        bottom = vertical_padding - top
        canvas = cv2.copyMakeBorder(
            resized,
            top,
            bottom,
            left,
            right,
            cv2.BORDER_CONSTANT,
            value=(114, 114, 114),
        )
        scale_x = resized_width / original_width
        scale_y = resized_height / original_height
        pad_x = float(left)
        pad_y = float(top)
    elif metadata.resize_strategy == ResizeStrategy.CROP:
        canvas = cv2.resize(rgb, (target_width, target_height), interpolation=cv2.INTER_LINEAR)
        scale_x = target_width / crop_width
        scale_y = target_height / crop_height
        pad_x = 0.0
        pad_y = 0.0
    else:
        canvas = cv2.resize(rgb, (target_width, target_height), interpolation=cv2.INTER_LINEAR)
        scale_x = target_width / original_width
        scale_y = target_height / original_height
        pad_x = 0.0
        pad_y = 0.0

    if canvas.shape[:2] != (target_height, target_width):
        raise ImageValidationError(
            f"Preprocessing produced unexpected shape {canvas.shape}; "
            f"expected {(target_height, target_width, 3)}."
        )

    tensor = canvas.astype(np.float32)
    mean = np.asarray(metadata.mean, dtype=np.float32)
    std = np.asarray(metadata.std, dtype=np.float32)
    tensor = (tensor - mean) / std
    tensor = np.transpose(tensor, (2, 0, 1))[None, ...]

    return PreprocessedTensor(
        tensor=np.ascontiguousarray(tensor, dtype=np.float32),
        metadata=PreprocessMetadata(
            original_width=original_width,
            original_height=original_height,
            input_width=target_width,
            input_height=target_height,
            scale_x=scale_x,
            scale_y=scale_y,
            pad_x=pad_x,
            pad_y=pad_y,
            crop_x=crop_x,
            crop_y=crop_y,
        ),
    )


class OpenCVPreprocessor:
    """Reusable OpenCV preprocessor with optional default model metadata."""

    def __init__(self, metadata: ModelMetadata | None = None) -> None:
        self.metadata = metadata or ModelMetadata()

    def preprocess(
        self, frame: ImageFrame, metadata: ModelMetadata | None = None
    ) -> PreprocessedTensor:
        return preprocess_image(frame, metadata or self.metadata)

    def __call__(
        self, frame: ImageFrame, metadata: ModelMetadata | None = None
    ) -> PreprocessedTensor:
        return self.preprocess(frame, metadata)


OpenCVImagePreprocessor = OpenCVPreprocessor

__all__ = [
    "OpenCVImagePreprocessor",
    "OpenCVPreprocessor",
    "preprocess_image",
    "validate_image",
]
