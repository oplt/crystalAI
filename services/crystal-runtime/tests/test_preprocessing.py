"""Tests for OpenCV image validation and preprocessing."""

import numpy as np
import pytest

from crystal_runtime.config import ModelMetadata, ResizeStrategy
from crystal_runtime.contracts import ImageFrame
from crystal_runtime.exceptions import ImageValidationError
from crystal_runtime.preprocessing import preprocess_image, validate_image


def test_validate_image_rejects_empty_array() -> None:
    frame = ImageFrame(source="mem", image=np.array([]), width=10, height=10, channels=3)
    with pytest.raises(ImageValidationError, match="empty"):
        validate_image(frame)


def test_preprocess_letterbox_preserves_aspect_ratio() -> None:
    image = np.zeros((320, 640, 3), dtype=np.uint8)
    frame = ImageFrame(source="mem", image=image, width=640, height=320, channels=3)
    meta = ModelMetadata(
        input_width=640,
        input_height=640,
        resize_strategy=ResizeStrategy.LETTERBOX,
    )

    result = preprocess_image(frame, meta)

    assert result.tensor.shape == (1, 3, 640, 640)
    assert result.tensor.dtype == np.float32
    assert result.metadata.scale_x == pytest.approx(1.0)
    assert result.metadata.scale_y == pytest.approx(1.0)
    assert result.metadata.pad_y == pytest.approx(160.0)


def test_letterbox_uses_actual_rounded_scale_for_coordinate_restoration() -> None:
    frame = ImageFrame(
        source="mem",
        image=np.zeros((2, 3, 3), dtype=np.uint8),
        width=3,
        height=2,
        channels=3,
    )
    metadata = ModelMetadata(
        input_width=4,
        input_height=4,
        resize_strategy=ResizeStrategy.LETTERBOX,
    )

    result = preprocess_image(frame, metadata)

    assert result.metadata.scale_x == pytest.approx(4 / 3)
    assert result.metadata.scale_y == pytest.approx(3 / 2)


def test_preprocess_center_crop_tracks_offsets() -> None:
    frame = ImageFrame(
        source="mem",
        image=np.zeros((50, 100, 3), dtype=np.uint8),
        width=100,
        height=50,
        channels=3,
    )
    metadata = ModelMetadata(
        input_width=64,
        input_height=64,
        resize_strategy="crop",
    )

    result = preprocess_image(frame, metadata)

    assert result.tensor.shape == (1, 3, 64, 64)
    assert result.metadata.crop_x == pytest.approx(25.0)
    assert result.metadata.crop_y == pytest.approx(0.0)
    assert result.metadata.scale_x == pytest.approx(64 / 50)
    assert result.metadata.scale_y == pytest.approx(64 / 50)


def test_preprocess_stretch_scales_independently() -> None:
    image = np.zeros((200, 400, 3), dtype=np.uint8)
    frame = ImageFrame(source="mem", image=image, width=400, height=200, channels=3)
    meta = ModelMetadata(
        input_width=640,
        input_height=640,
        resize_strategy=ResizeStrategy.STRETCH,
    )

    result = preprocess_image(frame, meta)

    assert result.tensor.shape == (1, 3, 640, 640)
    assert result.metadata.scale_x == pytest.approx(1.6)
    assert result.metadata.scale_y == pytest.approx(3.2)
    assert result.metadata.pad_x == 0.0
    assert result.metadata.pad_y == 0.0
